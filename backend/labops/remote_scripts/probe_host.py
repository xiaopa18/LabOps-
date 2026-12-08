import json
import os
import re
import shutil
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


def _normalize_pci_bus_id(bus_id: str) -> str:
    pci_norm = bus_id.strip().lower()
    if pci_norm.startswith("00000000:"):
        pci_norm = "0000:" + pci_norm.split(":", 1)[1]
    elif pci_norm.count(":") == 1:
        pci_norm = "0000:" + pci_norm
    return pci_norm


def _pci_numa_node(bus_id: str) -> int:
    pci_norm = _normalize_pci_bus_id(bus_id)
    numa_file = Path(f"/sys/bus/pci/devices/{pci_norm}/numa_node")
    if numa_file.is_file():
        try:
            parsed = int(numa_file.read_text().strip())
            return parsed if parsed >= 0 else 0
        except ValueError:
            return 0
    return 0


def _safe_float(raw: str, default: float = 0.0) -> float:
    try:
        return float(raw.strip())
    except (ValueError, AttributeError):
        return default


def _read_kernel_nvidia_version() -> str:
    ver_file = Path("/proc/driver/nvidia/version")
    if not ver_file.is_file():
        return ""
    try:
        first_line = ver_file.read_text(errors="replace").splitlines()[0]
        m = re.search(r"Module(?:\s+for\s+\S+)?\s+([0-9]+\.[0-9]+(?:\.[0-9]+)*)", first_line)
        return m.group(1) if m else ""
    except Exception:
        return ""


def _fallback_discover_physical_gpus() -> list[tuple[str, int]]:
    """Fallback physical GPU model and NUMA discovery via /proc/driver/nvidia or sysfs PCI."""
    found: list[tuple[str, int]] = []
    proc_gpus = Path("/proc/driver/nvidia/gpus")
    if proc_gpus.is_dir():
        try:
            for entry in sorted(proc_gpus.iterdir(), key=lambda p: p.name):
                info_file = entry / "information"
                model = "NVIDIA GPU"
                if info_file.is_file():
                    for line in info_file.read_text(errors="replace").splitlines():
                        if line.strip().startswith("Model:"):
                            parsed_model = line.split(":", 1)[1].strip()
                            if parsed_model:
                                model = parsed_model
                            break
                found.append((model, _pci_numa_node(entry.name)))
        except Exception:
            pass
    if found:
        return found

    pci_root = Path("/sys/bus/pci/devices")
    if pci_root.is_dir():
        try:
            for entry in sorted(pci_root.iterdir(), key=lambda p: p.name):
                vendor_f = entry / "vendor"
                class_f = entry / "class"
                if not (vendor_f.is_file() and class_f.is_file()):
                    continue
                vendor = vendor_f.read_text().strip().lower()
                dev_class = class_f.read_text().strip().lower()
                if vendor == "0x10de" and (dev_class.startswith("0x0300") or dev_class.startswith("0x0302")):
                    found.append((f"NVIDIA GPU ({entry.name})", _pci_numa_node(entry.name)))
        except Exception:
            pass
    return found


def probe_gpus() -> tuple[list[str], list[int], list[dict[str, int]], list[int], str]:
    models: list[str] = []
    busy: list[int] = []
    memory: list[dict[str, int]] = []
    gpu_numa: list[int] = []
    gpu_error = ""

    smi_bin = shutil.which("nvidia-smi") or (
        "/usr/bin/nvidia-smi" if Path("/usr/bin/nvidia-smi").is_file() else ""
    )

    if smi_bin:
        try:
            res = subprocess.run(
                [
                    smi_bin,
                    "--query-gpu=index,name,pci.bus_id,utilization.gpu,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if res.returncode == 0:
                for line in res.stdout.strip().splitlines():
                    cols = [c.strip() for c in line.split(",")]
                    if len(cols) < 6:
                        continue
                    _, name, bus_id, util_s, used_mib, total_mib = cols[:6]
                    models.append(name)
                    busy.append(int(_safe_float(util_s, 0.0)))
                    used_gb = round(_safe_float(used_mib, 0.0) / 1024)
                    cap_gb = max(1, round(_safe_float(total_mib, 1024.0) / 1024))
                    memory.append({"used": used_gb, "capacity": cap_gb})
                    gpu_numa.append(_pci_numa_node(bus_id))
                if models:
                    return models, busy, memory, gpu_numa, ""
            else:
                raw_err = (res.stderr or res.stdout or "").strip()
                err_lines = [ln.strip() for ln in raw_err.splitlines() if ln.strip()]
                gpu_error = " | ".join(err_lines[:2]) if err_lines else f"nvidia-smi exited with code {res.returncode}"
                kver = _read_kernel_nvidia_version()
                if kver and kver not in gpu_error:
                    gpu_error = f"{gpu_error} (Kernel Module: {kver})"
        except subprocess.TimeoutExpired:
            gpu_error = "nvidia-smi timed out (>8s)"
        except Exception as exc:
            gpu_error = f"nvidia-smi failed: {exc}"

    fallback_gpus = _fallback_discover_physical_gpus()
    if fallback_gpus:
        for model, nid in fallback_gpus:
            models.append(model)
            busy.append(-1)
            memory.append({"used": 0, "capacity": 0})
            gpu_numa.append(nid)
        if not gpu_error:
            gpu_error = "nvidia-smi unavailable; physical GPUs detected via kernel/PCI bus"

    return models, busy, memory, gpu_numa, gpu_error


def _is_boot_mount(mount: str) -> bool:
    return mount in ("/boot", "/boot/efi", "/efi", "/recovery") or mount.startswith("/boot/")


def probe_drives(
    ds1: dict[str, tuple[int, int, int]],
    ds2: dict[str, tuple[int, int, int]],
    dt: float,
) -> tuple[list[dict], int]:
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

        # Use -l (--local) to skip stale/slow remote NFS/CIFS mounts, and always parse valid stdout lines
        # even when df returns a non-zero exit code due to inaccessible or stale mounts.
        df_res = subprocess.run(["df", "-l", "-B1", "-P"], capture_output=True, text=True, timeout=4)
        if not df_res.stdout.strip():
            df_res = subprocess.run(["df", "-B1", "-P"], capture_output=True, text=True, timeout=4)

        df_by_mount: dict[str, tuple[int, int]] = {}
        df_by_dev: dict[str, tuple[int, int, str]] = {}
        for line in df_res.stdout.splitlines()[1:]:
            parts = line.split(None, 5)
            if len(parts) < 6:
                continue
            try:
                fs_spec = parts[0]
                cap_val = int(parts[1])
                used_val = int(parts[2])
                mnt_val = parts[5].strip()
            except ValueError:
                continue
            if not mnt_val or mnt_val.startswith("/snap"):
                continue
            df_by_mount[mnt_val] = (used_val, cap_val)
            if fs_spec.startswith("/dev/"):
                dev_short = Path(fs_spec).name
                df_by_dev[dev_short] = (used_val, cap_val, mnt_val)
                try:
                    real_short = Path(os.path.realpath(fs_spec)).name
                    df_by_dev[real_short] = (used_val, cap_val, mnt_val)
                except Exception:
                    pass

        def collect_subtree_nodes(node: dict) -> list[dict]:
            items = [node]
            for ch in node.get("children") or []:
                items.extend(collect_subtree_nodes(ch))
            return items

        if lsblk.returncode == 0 and lsblk.stdout.strip():
            doc = json.loads(lsblk.stdout)
            for dev in doc.get("blockdevices") or []:
                if dev.get("type") != "disk":
                    continue
                name = dev.get("name", "")
                if name.startswith(("loop", "ram", "zram")):
                    continue

                seen_mounts: set[str] = set()
                part_stats: list[tuple[str, int, int]] = []
                for sub in collect_subtree_nodes(dev):
                    sub_name = str(sub.get("name") or "")
                    raw_mnt = str(sub.get("mountpoint") or "").strip()
                    if raw_mnt == "[SWAP]" or raw_mnt.startswith("/snap"):
                        raw_mnt = ""

                    if sub_name in df_by_dev:
                        u_b, c_b, df_mnt = df_by_dev[sub_name]
                        eff_mnt = df_mnt or raw_mnt
                        if eff_mnt and eff_mnt not in seen_mounts and not eff_mnt.startswith("/snap"):
                            seen_mounts.add(eff_mnt)
                            part_stats.append((eff_mnt, u_b, c_b))
                            continue

                    if raw_mnt and raw_mnt not in seen_mounts:
                        seen_mounts.add(raw_mnt)
                        if raw_mnt in df_by_mount:
                            u_b, c_b = df_by_mount[raw_mnt]
                        else:
                            u_b, c_b = 0, int(sub.get("size") or 0)
                        part_stats.append((raw_mnt, u_b, c_b))

                if not part_stats:
                    continue

                used_b = sum(u for _, u, _ in part_stats)
                cap_b = sum(c for _, _, c in part_stats)
                if cap_b <= 0:
                    cap_b = int(dev.get("size") or 0)
                if cap_b <= 0:
                    continue

                non_boot = [p for p in part_stats if not _is_boot_mount(p[0])]
                candidates = non_boot if non_boot else part_stats
                primary_mount = max(
                    candidates,
                    key=lambda p: (p[2], 1 if p[0] in ("/", "/data") else 0),
                )[0]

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

    gpu_models, gpu_busy, gpu_mem, gpu_numa, gpu_error = probe_gpus()
    drives, disk_pct = probe_drives(ds1, ds2, dt)
    print(
        json.dumps(
            {
                "numa": numa_list,
                "gpu": gpu_models,
                "gpuBusy": gpu_busy,
                "gpuMemory": gpu_mem,
                "gpuNuma": gpu_numa,
                "gpuError": gpu_error,
                "drives": drives,
                "disk": disk_pct,
            }
        )
    )


if __name__ == "__main__":
    main()
