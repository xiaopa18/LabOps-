import json
import os
import re
import subprocess
import time
from pathlib import Path


def parse_cpulist(spec: str) -> list[int]:
    cpus: list[int] = []
    for part in spec.strip().split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            cpus.extend(range(int(start), int(end) + 1))
        else:
            cpus.append(int(part))
    return cpus


def read_proc_stat() -> dict[int, tuple[int, int]]:
    out: dict[int, tuple[int, int]] = {}
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if not line.startswith("cpu") or line.startswith("cpu "):
                continue
            parts = line.split()
            cpu_id = int(parts[0][3:])
            vals = [int(x) for x in parts[1:]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            out[cpu_id] = (idle, total)
    except Exception:
        pass
    return out


def read_diskstats() -> dict[str, tuple[int, int, int]]:
    out: dict[str, tuple[int, int, int]] = {}
    try:
        for line in Path("/proc/diskstats").read_text().splitlines():
            parts = line.split()
            if len(parts) < 14:
                continue
            name = parts[2]
            sectors_read = int(parts[5])
            sectors_written = int(parts[9])
            io_ticks_ms = int(parts[12])
            out[name] = (sectors_read, sectors_written, io_ticks_ms)
    except Exception:
        pass
    return out


def discover_numa_nodes() -> list[tuple[int, list[int], int, int]]:
    node_root = Path("/sys/devices/system/node")
    nodes: list[tuple[int, list[int], int, int]] = []
    if node_root.is_dir():
        for entry in sorted(node_root.iterdir(), key=lambda p: p.name):
            m = re.match(r"^node(\d+)$", entry.name)
            if not m:
                continue
            nid = int(m.group(1))
            cpulist_file = entry / "cpulist"
            cpus = parse_cpulist(cpulist_file.read_text()) if cpulist_file.is_file() else []
            mem_total_kb = 0
            mem_used_kb = 0
            meminfo_file = entry / "meminfo"
            if meminfo_file.is_file():
                mem_free_kb = 0
                file_pages_kb = 0
                for line in meminfo_file.read_text().splitlines():
                    if "MemTotal:" in line:
                        mem_total_kb = int(line.split()[-2])
                    elif "MemFree:" in line:
                        mem_free_kb = int(line.split()[-2])
                    elif "FilePages:" in line:
                        file_pages_kb = int(line.split()[-2])
                mem_used_kb = max(0, mem_total_kb - mem_free_kb - file_pages_kb // 2)
            nodes.append((nid, cpus, mem_used_kb, mem_total_kb))
    if not nodes:
        cpu_cnt = os.cpu_count() or 1
        mem_total_kb = 0
        mem_avail_kb = 0
        if Path("/proc/meminfo").is_file():
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    mem_total_kb = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail_kb = int(line.split()[1])
        nodes.append((0, list(range(cpu_cnt)), max(0, mem_total_kb - mem_avail_kb), mem_total_kb))
    return nodes


def probe_gpus() -> tuple[list[str], list[int], list[dict[str, int]], list[int]]:
    models: list[str] = []
    busy: list[int] = []
    memory: list[dict[str, int]] = []
    gpu_numa: list[int] = []
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,pci.bus_id,utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode != 0:
            return models, busy, memory, gpu_numa
        for line in res.stdout.strip().splitlines():
            cols = [c.strip() for c in line.split(",")]
            if len(cols) < 6:
                continue
            _, name, bus_id, util_s, used_mib, total_mib = cols[:6]
            models.append(name)
            busy.append(int(float(util_s or 0)))
            used_gb = round(float(used_mib or 0) / 1024)
            cap_gb = max(1, round(float(total_mib or 1024) / 1024))
            memory.append({"used": used_gb, "capacity": cap_gb})
            pci_norm = bus_id.lower()
            if pci_norm.startswith("00000000:"):
                pci_norm = "0000:" + pci_norm.split(":", 1)[1]
            numa_file = Path(f"/sys/bus/pci/devices/{pci_norm}/numa_node")
            nid = 0
            if numa_file.is_file():
                try:
                    parsed = int(numa_file.read_text().strip())
                    nid = parsed if parsed >= 0 else 0
                except ValueError:
                    nid = 0
            gpu_numa.append(nid)
    except Exception:
        pass
    return models, busy, memory, gpu_numa


def probe_drives(ds1: dict[str, tuple[int, int, int]], ds2: dict[str, tuple[int, int, int]], dt: float) -> tuple[list[dict], int]:
    drives: list[dict] = []
    total_used_b = 0
    total_cap_b = 0
    try:
        lsblk = subprocess.run(
            ["lsblk", "-J", "-b", "-o", "NAME,TYPE,ROTA,TRAN,MOUNTPOINT,SIZE"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        df_res = subprocess.run(["df", "-B1", "-P"], capture_output=True, text=True, timeout=4)
        df_by_mount: dict[str, tuple[int, int]] = {}
        if df_res.returncode == 0:
            for line in df_res.stdout.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 6:
                    try:
                        df_by_mount[parts[5]] = (int(parts[2]), int(parts[1]))
                    except ValueError:
                        pass

        def find_mounts(node: dict) -> list[str]:
            mounts = [node["mountpoint"]] if node.get("mountpoint") else []
            for ch in node.get("children") or []:
                mounts.extend(find_mounts(ch))
            return [m for m in mounts if m and not m.startswith("/snap")]

        if lsblk.returncode == 0:
            doc = json.loads(lsblk.stdout)
            for dev in doc.get("blockdevices") or []:
                if dev.get("type") != "disk":
                    continue
                name = dev.get("name", "")
                if name.startswith("loop") or name.startswith("ram"):
                    continue
                mounts = find_mounts(dev)
                if not mounts:
                    continue
                primary_mount = "/" if "/" in mounts else mounts[0]
                used_b, cap_b = df_by_mount.get(primary_mount, (0, int(dev.get("size") or 0)))
                if cap_b <= 0:
                    continue
                total_used_b += used_b
                total_cap_b += cap_b
                tran = str(dev.get("tran") or "").lower()
                rota = dev.get("rota") in (True, 1, "1")
                media = "NVMe SSD" if ("nvme" in name or tran == "nvme") else ("HDD" if rota else "SATA SSD")
                s1 = ds1.get(name, (0, 0, 0))
                s2 = ds2.get(name, s1)
                read_mb = max(0, round(((s2[0] - s1[0]) * 512) / (1024 * 1024 * dt)))
                write_mb = max(0, round(((s2[1] - s1[1]) * 512) / (1024 * 1024 * dt)))
                busy_pct = min(100, max(0, round(((s2[2] - s1[2]) / (dt * 1000.0)) * 100)))
                drives.append(
                    {
                        "id": name,
                        "mount": primary_mount,
                        "media": media,
                        "used": max(1, round(used_b / (1024**3))) if used_b > 0 else 0,
                        "capacity": max(1, round(cap_b / (1024**3))),
                        "busy": busy_pct,
                        "io": [read_mb, write_mb],
                    }
                )
    except Exception:
        pass
    disk_pct = round(total_used_b * 100 / total_cap_b) if total_cap_b > 0 else 0
    return drives, disk_pct


def main() -> None:
    nodes_raw = discover_numa_nodes()
    stat1 = read_proc_stat()
    ds1 = read_diskstats()
    t1 = time.monotonic()
    time.sleep(0.18)
    stat2 = read_proc_stat()
    ds2 = read_diskstats()
    dt = max(0.05, time.monotonic() - t1)

    numa_list = []
    for nid, cpus, mem_used_kb, mem_total_kb in nodes_raw:
        idle_delta = 0
        total_delta = 0
        for cid in cpus:
            if cid in stat1 and cid in stat2:
                idle_delta += max(0, stat2[cid][0] - stat1[cid][0])
                total_delta += max(0, stat2[cid][1] - stat1[cid][1])
        cpu_pct = round((1.0 - idle_delta / total_delta) * 100) if total_delta > 0 else 0
        cap_gb = max(1, round(mem_total_kb / (1024 * 1024)))
        mem_pct = min(100, max(0, round(mem_used_kb * 100 / mem_total_kb))) if mem_total_kb > 0 else 0
        numa_list.append(
            {
                "id": nid,
                "cpu": cpu_pct,
                "mem": mem_pct,
                "cores": len(cpus),
                "capacity": cap_gb,
                "cpulist": ",".join(str(c) for c in cpus),
            }
        )

    gpu_models, gpu_busy, gpu_mem, gpu_numa = probe_gpus()
    drives, disk_pct = probe_drives(ds1, ds2, dt)
    print(
        json.dumps(
            {
                "numa": numa_list,
                "gpu": gpu_models,
                "gpuBusy": gpu_busy,
                "gpuMemory": gpu_mem,
                "gpuNuma": gpu_numa,
                "drives": drives,
                "disk": disk_pct,
            }
        )
    )


if __name__ == "__main__":
    main()
