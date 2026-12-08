from __future__ import annotations

import asyncio
import json
import shlex
import time
from pathlib import Path
from typing import Any

from ..config import LabOpsSettings
from ..db.connection import Database
from ..errors import LabOpsError
from ..events import EventBus
from .ssh_transport import SSHTransport
from .workspace_fs import sha256_bytes


def _mock_single_sample(topology: dict[str, Any], kind: str, dev_id: int | str) -> dict[str, float]:
    if kind == "gpu":
        idx = int(dev_id)
        gpus = topology.get("gpu") or []
        is_h100 = idx < len(gpus) and "H100" in gpus[idx]
        return {
            "fp32": round((56.4 if is_h100 else 18.2) - idx * 0.25, 1),
            "fp16": round((743.0 if is_h100 else 271.0) - idx * 2.5, 1),
            "bw": round((2784.0 if is_h100 else 1514.0) + idx * 7.0, 1),
        }
    if kind == "numa":
        idx = int(dev_id)
        return {
            "read": round(146.2 - idx * 2.3, 1),
            "write": round(110.4 - idx * 1.8, 1),
        }
    drives = topology.get("drives") or []
    drv = next((d for d in drives if d.get("id") == str(dev_id)), None)
    profile = drv.get("profile") if drv and isinstance(drv.get("profile"), list) else [1200, 900]
    return {
        "read": round(profile[0] * 0.92),
        "write": round(profile[1] * 0.88),
    }


def _mock_pair_sample(topology: dict[str, Any], kind: str, source: int, target: int) -> dict[str, float]:
    if kind == "gpu":
        gpu_numa = topology.get("gpuNuma") or []
        gpus = topology.get("gpu") or []
        same_numa = (
            source < len(gpu_numa)
            and target < len(gpu_numa)
            and gpu_numa[source] == gpu_numa[target]
        )
        is_h100 = source < len(gpus) and "H100" in gpus[source]
        base = (345.0 if same_numa else 303.0) if is_h100 else 198.0
        return {"bandwidth": round(base - source * 2.1 + target * 1.2, 1)}
    dist = abs(source - target)
    return {
        "read": round(105.8 - dist * 3.1 - source * 0.8, 1),
        "write": round(79.9 - dist * 2.4 - target * 0.6, 1),
    }


class ServerManager:
    """管理服务器登记、无状态 SSH 周期探测、单机与跨设备基准测试。"""

    def __init__(self, settings: LabOpsSettings, db: Database, ssh: SSHTransport, events: EventBus) -> None:
        self.settings = settings
        self.db = db
        self.ssh = ssh
        self.events = events
        self._probe_script = (
            Path(__file__).resolve().parents[1] / "remote_scripts" / "probe_host.py"
        ).read_text(encoding="utf-8")
        self._bench_src_dir = Path(__file__).resolve().parents[1] / "bench_src"
        self._bench_suite_hash = sha256_bytes(
            (self._bench_src_dir / "host_bench.cpp").read_bytes()
            + (self._bench_src_dir / "gpu_bench.cu").read_bytes()
        )[:12]
        self._probe_task: asyncio.Task[Any] | None = None
        self._wakeup_event = asyncio.Event()

    async def start_background_prober(self) -> None:
        self._probe_task = asyncio.create_task(self._probe_loop(), name="server-probe-loop")

    async def stop_background_prober(self) -> None:
        if self._probe_task is not None:
            self._probe_task.cancel()
            await asyncio.gather(self._probe_task, return_exceptions=True)
            self._probe_task = None

    async def get_probe_interval(self) -> int:
        row = await self.db.fetch_one("SELECT MIN(probe_interval_sec) AS iv FROM servers")
        val = row["iv"] if row and row["iv"] else 30
        return max(5, int(val))

    async def set_probe_interval(self, interval: int) -> int:
        if not isinstance(interval, int) or interval < 5:
            raise LabOpsError(400, "探测周期需为至少 5 秒的整数。")
        async with self.db.transaction() as conn:
            await conn.execute("UPDATE servers SET probe_interval_sec = ?", (interval,))
        await self.db.set_kv("probe_interval_sec", interval)
        self._wakeup_event.set()
        self.events.publish("server.probed", {"probeInterval": interval})
        return interval

    async def _probe_loop(self) -> None:
        while True:
            interval = await self.get_probe_interval()
            self._wakeup_event.clear()
            try:
                await asyncio.wait_for(self._wakeup_event.wait(), timeout=float(interval))
                continue
            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                raise
            try:
                await self.probe_all_servers()
            except Exception:
                pass

    async def get_running_bindings(self) -> dict[str, dict[str, dict[int, str]]]:
        rows = await self.db.fetch_all(
            "SELECT id, COALESCE(executed_server, target_server) AS srv, bound_numa_ids_json, bound_gpu_ids_json "
            "FROM runs WHERE state = '运行中'"
        )
        mapping: dict[str, dict[str, dict[int, str]]] = {}
        for r in rows:
            srv = r["srv"]
            if not srv:
                continue
            entry = mapping.setdefault(srv, {"numa": {}, "gpu": {}})
            for nid in json.loads(r["bound_numa_ids_json"] or "[]"):
                entry["numa"][int(nid)] = r["id"]
            for gid in json.loads(r["bound_gpu_ids_json"] or "[]"):
                entry["gpu"][int(gid)] = r["id"]
        return mapping

    def serialize_server_row(self, row: dict[str, Any]) -> dict[str, Any]:
        topo = json.loads(row["topology_json"] or "{}")
        return {
            "id": row["alias"],
            "title": row["title"] or "SSH 实验节点",
            "ready": bool(row["online"]),
            "isMock": bool(row["is_mock"]),
            "host": row["host_cmd"] or f"ssh {row['alias']}",
            "probeInterval": row["probe_interval_sec"],
            "cpuThreshold": row["cpu_threshold_pct"],
            "gpuThreshold": row["gpu_threshold_pct"],
            "lastProbeAt": row["last_probe_at"],
            "lastError": row["last_error"] or "",
            "gpu": topo.get("gpu") or [],
            "gpuBusy": topo.get("gpuBusy") or [],
            "gpuMemory": topo.get("gpuMemory") or [],
            "gpuNuma": topo.get("gpuNuma") or [],
            "gpuError": topo.get("gpuError") or "",
            "disk": topo.get("disk", 0),
            "numa": topo.get("numa") or [],
            "drives": topo.get("drives") or [],
        }

    async def list_servers_state(self) -> dict[str, Any]:
        rows = await self.db.fetch_all("SELECT * FROM servers ORDER BY created_at ASC, alias ASC")
        servers = [self.serialize_server_row(r) for r in rows]
        dev_rows = await self.db.fetch_all("SELECT * FROM device_benchmarks")
        pair_rows = await self.db.fetch_all("SELECT * FROM pair_benchmarks")

        device_benchmarks: dict[str, Any] = {}
        for d in dev_rows:
            key = f"{d['server_alias']}/{d['device_kind']}/{d['device_id']}"
            device_benchmarks[key] = {**json.loads(d["metrics_json"]), "time": d["time_label"]}

        pair_benchmarks: dict[str, Any] = {}
        for p in pair_rows:
            key = f"{p['server_alias']}/{p['matrix_kind']}/{p['source_id']}/{p['target_id']}"
            pair_benchmarks[key] = {**json.loads(p["metrics_json"]), "time": p["time_label"]}

        interval = await self.db.get_kv("probe_interval_sec", None)
        if interval is None:
            interval = servers[0]["probeInterval"] if servers else 30
        latest_probe = max((r["last_probe_at"] or 0 for r in rows), default=0)
        probe_time = (
            "最近探测 " + time.strftime("%H:%M:%S", time.localtime(latest_probe / 1000))
            if latest_probe
            else "等待首次探测"
        )
        return {
            "servers": servers,
            "deviceBenchmarks": device_benchmarks,
            "pairBenchmarks": pair_benchmarks,
            "probeInterval": int(interval),
            "probeTime": probe_time,
        }

    async def add_server(self, alias: str, title: str = "") -> dict[str, Any]:
        cleaned = self.ssh.validate_alias(alias)
        existing = await self.db.fetch_one("SELECT alias FROM servers WHERE alias = ?", (cleaned,))
        if existing is not None:
            raise LabOpsError(409, "请输入有效且尚未登记的 SSH Host 别名。")

        interval = await self.get_probe_interval()
        now = int(time.time() * 1000)

        # 演示沙箱严格隔离：绝不解析或连接真实 SSH 主机，仅在沙箱内登记模拟节点
        if self.settings.is_demo:
            caption = title.strip() or f"演示沙箱节点 ({cleaned})"
            mock_topo = {
                "gpu": ["NVIDIA A100 80GB", "NVIDIA A100 80GB"],
                "gpuBusy": [4, 6],
                "gpuMemory": [{"used": 1, "capacity": 80}, {"used": 2, "capacity": 80}],
                "gpuNuma": [0, 1],
                "disk": 28,
                "numa": [
                    {"id": 0, "cpu": 8, "mem": 18, "cores": 16, "capacity": 256, "cpulist": "0-15"},
                    {"id": 1, "cpu": 6, "mem": 14, "cores": 16, "capacity": 256, "cpulist": "16-31"},
                ],
                "drives": [
                    {
                        "id": "nvme0n1",
                        "mount": "/data",
                        "media": "NVMe SSD",
                        "used": 540,
                        "capacity": 1920,
                        "busy": 3,
                        "io": [18, 9],
                        "profile": [5200, 4100],
                    }
                ],
            }
            async with self.db.transaction() as conn:
                await conn.execute(
                    """
                    INSERT INTO servers
                    (alias, title, host_cmd, online, is_mock, probe_interval_sec, topology_json, last_probe_at, created_at)
                    VALUES (?, ?, ?, 1, 1, ?, ?, ?, ?)
                    """,
                    (cleaned, caption, f"mock-ssh {cleaned}", interval, json.dumps(mock_topo, ensure_ascii=False), now, now),
                )
            updated_demo = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (cleaned,))
            assert updated_demo is not None
            serialized_demo = self.serialize_server_row(updated_demo)
            self.events.publish("server.probed", {"alias": cleaned, "online": True})
            return serialized_demo

        cfg_info = await self.ssh.inspect_host_config(cleaned)
        caption = title.strip() or (
            f"{cfg_info.get('user', '') + '@' if cfg_info.get('user') else ''}{cfg_info.get('hostname', cleaned)}"
        )
        empty_topo = {"gpu": [], "gpuBusy": [], "gpuMemory": [], "gpuNuma": [], "disk": 0, "numa": [], "drives": []}
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO servers
                (alias, title, host_cmd, online, is_mock, probe_interval_sec, topology_json, created_at)
                VALUES (?, ?, ?, 0, 0, ?, ?, ?)
                """,
                (cleaned, caption, f"ssh {cleaned}", interval, json.dumps(empty_topo), now),
            )
        await self.probe_server(cleaned)
        updated = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (cleaned,))
        assert updated is not None
        return self.serialize_server_row(updated)

    async def update_server(
        self,
        alias: str,
        *,
        title: str,
        cpu_threshold: float,
        gpu_threshold: float,
    ) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (alias,))
        if row is None:
            raise LabOpsError(404, f"找不到服务器 {alias}。")
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                UPDATE servers
                SET title = ?, cpu_threshold_pct = ?, gpu_threshold_pct = ?
                WHERE alias = ?
                """,
                (title.strip() or row["title"], float(cpu_threshold), float(gpu_threshold), alias),
            )
        updated = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (alias,))
        assert updated is not None
        self.events.publish("server.probed", {"alias": alias})
        return self.serialize_server_row(updated)

    async def delete_server(self, alias: str) -> None:
        row = await self.db.fetch_one("SELECT alias FROM servers WHERE alias = ?", (alias,))
        if row is None:
            raise LabOpsError(404, f"找不到服务器 {alias}。")
        active_run = await self.db.fetch_one(
            "SELECT id FROM runs WHERE (target_server = ? OR executed_server = ?) AND state IN ('排队中', '运行中')",
            (alias, alias),
        )
        if active_run is not None:
            raise LabOpsError(409, f"服务器 {alias} 仍有排队或运行中的任务 ({active_run['id']})，请先取消后再移除。")
        hist_run = await self.db.fetch_one("SELECT id FROM runs WHERE target_server = ?", (alias,))
        if hist_run is not None:
            raise LabOpsError(409, f"服务器 {alias} 存在历史运行记录 ({hist_run['id']})，请先删除关联运行记录后再移除。")

        # 同步清理数据集路径映射中的该主机条目
        ds_rows = await self.db.fetch_all("SELECT id, server_paths_json FROM datasets")
        async with self.db.transaction() as conn:
            for d in ds_rows:
                paths = json.loads(d["server_paths_json"] or "{}")
                filtered = {k: v for k, v in paths.items() if k.lower() != alias.lower()}
                if len(filtered) != len(paths):
                    await conn.execute(
                        "UPDATE datasets SET server_paths_json = ? WHERE id = ?",
                        (json.dumps(filtered, ensure_ascii=False), d["id"]),
                    )
            await conn.execute("DELETE FROM servers WHERE alias = ?", (alias,))
        self.events.publish("server.probed", {"deleted": alias})

    async def probe_server(self, alias: str) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (alias,))
        if row is None:
            raise LabOpsError(404, f"找不到已登记的服务器 {alias}。")

        now = int(time.time() * 1000)

        # 独立演示沙箱模式下始终使用纯模拟探测，严禁访问本机任何真实 SSH 主机
        if self.settings.is_demo:
            async with self.db.transaction() as conn:
                await conn.execute(
                    "UPDATE servers SET is_mock = 1, last_probe_at = ? WHERE alias = ?",
                    (now, alias),
                )
            updated = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (alias,))
            assert updated is not None
            serialized_demo = self.serialize_server_row(updated)
            self.events.publish("server.probed", {"alias": alias, "online": serialized_demo["ready"]})
            return serialized_demo

        try:
            res = await self.ssh.run_script(
                alias,
                self._probe_script,
                interpreter="python3 -",
                timeout=12.0,
            )
            if res.returncode != 0:
                raise LabOpsError(502, res.stderr_text.strip() or f"SSH 返回退出码 {res.returncode}")
            topo = json.loads(res.stdout_text.strip().splitlines()[-1])
            async with self.db.transaction() as conn:
                await conn.execute(
                    """
                    UPDATE servers
                    SET online = 1, is_mock = 0, topology_json = ?, last_probe_at = ?, last_error = NULL
                    WHERE alias = ?
                    """,
                    (json.dumps(topo, ensure_ascii=False), now, alias),
                )
        except Exception as exc:
            err_msg = exc.message if isinstance(exc, LabOpsError) else str(exc)
            async with self.db.transaction() as conn:
                await conn.execute(
                    """
                    UPDATE servers
                    SET online = 0, last_probe_at = ?, last_error = ?
                    WHERE alias = ?
                    """,
                    (now, err_msg[:400], alias),
                )

        updated = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (alias,))
        assert updated is not None
        serialized = self.serialize_server_row(updated)
        self.events.publish("server.probed", {"alias": alias, "online": serialized["ready"]})
        return serialized

    async def probe_all_servers(self) -> dict[str, Any]:
        rows = await self.db.fetch_all("SELECT alias FROM servers ORDER BY created_at ASC")
        if rows:
            await asyncio.gather(*(self.probe_server(r["alias"]) for r in rows), return_exceptions=True)
        state = await self.list_servers_state()
        self.events.publish("server.probed", {"probeTime": state["probeTime"]})
        return state

    async def _ensure_remote_bench_binaries(self, alias: str, need_gpu: bool) -> str:
        remote_bench_dir = f"{self.settings.remote_cache_root}/bench/{self._bench_suite_hash}"
        await self.ssh.push_directory(alias, self._bench_src_dir, remote_bench_dir, timeout=45.0)
        quoted_dir = self.ssh._quote_remote_dir(remote_bench_dir)
        compile_script = (
            f"set -e\ncd {quoted_dir}\n"
            "exec 9>.build.lock\nflock 9\n"
            "if [ ! -x ./labops_host_bench ]; then\n"
            "  g++ -O3 -fopenmp -pthread host_bench.cpp -o labops_host_bench || g++ -O3 -pthread host_bench.cpp -o labops_host_bench\n"
            "fi\n"
        )
        if need_gpu:
            compile_script += (
                "if command -v nvcc >/dev/null 2>&1 && [ ! -x ./labops_gpu_bench ]; then\n"
                "  nvcc -O3 gpu_bench.cu -lcublas -o labops_gpu_bench\n"
                "fi\n"
            )
        res = await self.ssh.run_script(alias, compile_script, interpreter="bash -s", timeout=180.0)
        if res.returncode != 0:
            raise LabOpsError(502, f"远端基准工具编译失败：{res.stderr_text.strip()[:300]}")
        return remote_bench_dir

    async def run_single_benchmarks(self, alias: str) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (alias,))
        if row is None:
            raise LabOpsError(404, f"找不到服务器 {alias}。")
        use_mock = bool(self.settings.is_demo)
        srv = self.serialize_server_row(row) if use_mock else await self.probe_server(alias)
        if not srv["ready"]:
            raise LabOpsError(409, "当前主机离线，无法执行性能基准测试。")

        bindings = await self.get_running_bindings()
        srv_bind = bindings.get(alias, {"numa": {}, "gpu": {}})
        cpu_thresh = srv["cpuThreshold"]
        gpu_thresh = srv["gpuThreshold"]

        tested = {"numa": 0, "gpu": 0, "disk": 0}
        skipped: list[str] = []
        now = int(time.time() * 1000)
        time_label = time.strftime("%m-%d %H:%M", time.localtime(now / 1000))

        remote_bench_dir = ""
        if not use_mock:
            remote_bench_dir = await self._ensure_remote_bench_binaries(
                alias,
                need_gpu=bool(srv["gpu"]) and not bool(srv.get("gpuError")),
            )

        quoted_bench = self.ssh._quote_remote_dir(remote_bench_dir) if remote_bench_dir else ""
        updates: list[tuple[str, str, dict[str, Any]]] = []

        # 1. NUMA 本地带宽（同时依据实时 CPU 占用率与活跃进程判定是否空闲）
        for nid, node in enumerate(srv["numa"]):
            if nid in srv_bind["numa"] or node.get("cpu", 0) >= cpu_thresh:
                skipped.append(f"NUMA {nid}")
                continue
            if use_mock:
                metrics = _mock_single_sample(srv, "numa", nid)
            else:
                cpulist = node.get("cpulist") or "0"
                cmd = f"{quoted_bench}/labops_host_bench numa-local {nid} {shlex.quote(str(cpulist))}"
                res = await self.ssh.exec_command(alias, cmd, timeout=60.0)
                if res.returncode != 0:
                    skipped.append(f"NUMA {nid}")
                    continue
                metrics = json.loads(res.stdout_text.strip().splitlines()[-1])
            updates.append(("numa", str(nid), metrics))
            tested["numa"] += 1

        # 2. GPU 算力与显存带宽
        gpu_has_err = bool(srv.get("gpuError"))
        for gid in range(len(srv["gpu"])):
            busy_val = srv["gpuBusy"][gid] if gid < len(srv["gpuBusy"]) else -1
            if gpu_has_err or busy_val < 0 or gid in srv_bind["gpu"] or busy_val >= gpu_thresh:
                skipped.append(f"GPU {gid}")
                continue
            if use_mock:
                metrics = _mock_single_sample(srv, "gpu", gid)
            else:
                cmd = f"{quoted_bench}/labops_gpu_bench single {gid}"
                res = await self.ssh.exec_command(alias, cmd, timeout=90.0)
                if res.returncode != 0:
                    skipped.append(f"GPU {gid}")
                    continue
                metrics = json.loads(res.stdout_text.strip().splitlines()[-1])
            updates.append(("gpu", str(gid), metrics))
            tested["gpu"] += 1

        # 3. 磁盘顺序读写
        for drv in srv["drives"]:
            drv_id = str(drv["id"])
            if use_mock:
                metrics = _mock_single_sample(srv, "disk", drv_id)
            else:
                mount = str(drv.get("mount") or "/tmp")
                cmd = f"{quoted_bench}/labops_host_bench disk {shlex.quote(mount)}"
                res = await self.ssh.exec_command(alias, cmd, timeout=90.0)
                if res.returncode != 0:
                    skipped.append(f"/dev/{drv_id}")
                    continue
                metrics = json.loads(res.stdout_text.strip().splitlines()[-1])
            updates.append(("disk", drv_id, metrics))
            tested["disk"] += 1

        async with self.db.transaction() as conn:
            for kind, dev_id, metrics in updates:
                await conn.execute(
                    """
                    INSERT INTO device_benchmarks (server_alias, device_kind, device_id, metrics_json, tested_at, time_label)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(server_alias, device_kind, device_id)
                    DO UPDATE SET metrics_json = excluded.metrics_json, tested_at = excluded.tested_at, time_label = excluded.time_label
                    """,
                    (alias, kind, dev_id, json.dumps(metrics), now, time_label),
                )

        prefix = "模拟测试完成" if use_mock else "基准测试完成"
        skip_suffix = f"已跳过占用中的 {'、'.join(skipped)}。" if skipped else ""
        notice = f"{prefix}：{tested['numa']} 个 NUMA、{tested['gpu']} 块 GPU、{tested['disk']} 块磁盘。{skip_suffix}"
        state = await self.list_servers_state()
        self.events.publish("benchmark.updated", {"alias": alias, "notice": notice})
        return {"notice": notice, "tested": tested, "skipped": skipped, "deviceBenchmarks": state["deviceBenchmarks"]}

    async def run_pair_benchmarks(
        self,
        alias: str,
        kind: str,
        *,
        batch: bool = False,
        source: int | None = None,
        target: int | None = None,
    ) -> dict[str, Any]:
        if kind not in ("gpu", "numa"):
            raise LabOpsError(400, "跨设备测试类型必须是 gpu 或 numa。")
        row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (alias,))
        if row is None:
            raise LabOpsError(404, f"找不到服务器 {alias}。")
        use_mock = bool(self.settings.is_demo)
        srv = self.serialize_server_row(row) if use_mock else await self.probe_server(alias)
        if not srv["ready"]:
            raise LabOpsError(409, "当前主机离线，请选择在线主机。")

        total_devs = len(srv["gpu"] if kind == "gpu" else srv["numa"])
        if total_devs < 2:
            raise LabOpsError(400, "当前主机没有至少两个同类设备。")

        bindings = await self.get_running_bindings()
        srv_bind = bindings.get(alias, {"numa": {}, "gpu": {}})
        cpu_thresh = srv["cpuThreshold"]
        gpu_thresh = srv["gpuThreshold"]

        def is_avail(idx: int) -> bool:
            if kind == "gpu":
                if srv.get("gpuError"):
                    return False
                busy_val = srv["gpuBusy"][idx] if idx < len(srv["gpuBusy"]) else -1
                return idx not in srv_bind["gpu"] and 0 <= busy_val < gpu_thresh
            cpu_val = srv["numa"][idx].get("cpu", 0) if idx < len(srv["numa"]) else 0
            return idx not in srv_bind["numa"] and cpu_val < cpu_thresh

        available_ids = [i for i in range(total_devs) if is_avail(i)]
        if batch:
            pairs = [(s, t) for s in available_ids for t in available_ids if s != t]
        else:
            if source is None or target is None or source == target or not (0 <= source < total_devs and 0 <= target < total_devs):
                raise LabOpsError(400, "请选择不同的有效源设备和目标设备。")
            if source not in available_ids or target not in available_ids:
                raise LabOpsError(409, "当前组合含正在占用的设备，请选择可用设备。")
            pairs = [(source, target)]

        if not pairs:
            return {"message": "当前没有可测的设备组合。", "count": 0, "pairBenchmarks": (await self.list_servers_state())["pairBenchmarks"]}

        remote_bench_dir = ""
        if not use_mock:
            remote_bench_dir = await self._ensure_remote_bench_binaries(alias, need_gpu=(kind == "gpu"))
        quoted_bench = self.ssh._quote_remote_dir(remote_bench_dir) if remote_bench_dir else ""

        now = int(time.time() * 1000)
        time_label = time.strftime("%m-%d %H:%M", time.localtime(now / 1000))
        saved_count = 0

        async with self.db.transaction() as conn:
            for s_id, t_id in pairs:
                if use_mock:
                    metrics = _mock_pair_sample(srv, kind, s_id, t_id)
                else:
                    if kind == "gpu":
                        cmd = f"{quoted_bench}/labops_gpu_bench pair {s_id} {t_id}"
                    else:
                        cpulist = srv["numa"][s_id].get("cpulist") or str(s_id)
                        cmd = f"{quoted_bench}/labops_host_bench numa-pair {s_id} {shlex.quote(str(cpulist))} {t_id}"
                    res = await self.ssh.exec_command(alias, cmd, timeout=90.0)
                    if res.returncode != 0:
                        continue
                    metrics = json.loads(res.stdout_text.strip().splitlines()[-1])
                await conn.execute(
                    """
                    INSERT INTO pair_benchmarks (server_alias, matrix_kind, source_id, target_id, metrics_json, tested_at, time_label)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(server_alias, matrix_kind, source_id, target_id)
                    DO UPDATE SET metrics_json = excluded.metrics_json, tested_at = excluded.tested_at, time_label = excluded.time_label
                    """,
                    (alias, kind, s_id, t_id, json.dumps(metrics), now, time_label),
                )
                saved_count += 1

        label = "模拟结果" if use_mock else "实测结果"
        msg = f"已保存 {saved_count} 个有向组合的{label}。" if saved_count else "当前没有可测的设备组合。"
        state = await self.list_servers_state()
        self.events.publish("benchmark.updated", {"alias": alias, "kind": kind, "count": saved_count})
        return {"message": msg, "count": saved_count, "pairBenchmarks": state["pairBenchmarks"]}
