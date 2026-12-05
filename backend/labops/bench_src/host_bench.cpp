// LabOps 内置单机 CPU/NUMA 内存带宽与磁盘顺序读写微基准套件
// 编译命令: g++ -O3 -fopenmp -pthread host_bench.cpp -o labops_host_bench
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include <chrono>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <sched.h>
#include <string>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <vector>

#ifdef _OPENMP
#include <omp.h>
#endif

#ifndef MPOL_BIND
#define MPOL_BIND 2
#endif

static std::string g_cleanup_file;

static void cleanup_handler(int sig) {
    if (!g_cleanup_file.empty()) {
        unlink(g_cleanup_file.c_str());
    }
    _exit(128 + sig);
}

static std::vector<int> parse_cpus(const char* spec) {
    std::vector<int> out;
    if (!spec || !*spec) return out;
    std::string s(spec);
    size_t pos = 0;
    while (pos < s.size()) {
        size_t comma = s.find(',', pos);
        std::string token = s.substr(pos, comma == std::string::npos ? std::string::npos : comma - pos);
        size_t dash = token.find('-');
        if (dash != std::string::npos) {
            int a = std::stoi(token.substr(0, dash));
            int b = std::stoi(token.substr(dash + 1));
            for (int c = a; c <= b; ++c) out.push_back(c);
        } else if (!token.empty()) {
            out.push_back(std::stoi(token));
        }
        if (comma == std::string::npos) break;
        pos = comma + 1;
    }
    return out;
}

static void bind_cpus(const std::vector<int>& cpus) {
    if (cpus.empty()) return;
    cpu_set_t mask;
    CPU_ZERO(&mask);
    for (int c : cpus) {
        if (c >= 0 && c < CPU_SETSIZE) CPU_SET(c, &mask);
    }
    sched_setaffinity(0, sizeof(mask), &mask);
}

static void* alloc_on_numa(size_t bytes, int node_id) {
    void* ptr = mmap(nullptr, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (ptr == MAP_FAILED) return nullptr;
    if (node_id >= 0 && node_id < 64) {
        unsigned long nodemask = (1UL << node_id);
#ifdef SYS_mbind
        syscall(SYS_mbind, ptr, bytes, MPOL_BIND, &nodemask, 64, 0);
#endif
    }
    // 强制预触页使物理页分配在目标 NUMA 节点
    uint64_t* p = static_cast<uint64_t*>(ptr);
    size_t n = bytes / sizeof(uint64_t);
    #pragma omp parallel for schedule(static)
    for (size_t i = 0; i < n; i += 512) {
        p[i] = i;
    }
    return ptr;
}

static int run_numa_bench(int mem_node, const std::vector<int>& thread_cpus) {
    bind_cpus(thread_cpus);
#ifdef _OPENMP
    if (!thread_cpus.empty()) {
        omp_set_num_threads(static_cast<int>(thread_cpus.size()));
    }
#endif
    const size_t bytes = 512ULL * 1024 * 1024;
    uint64_t* buf = static_cast<uint64_t*>(alloc_on_numa(bytes, mem_node));
    if (!buf) {
        std::fprintf(stderr, "mmap failed\n");
        return 1;
    }
    const size_t count = bytes / sizeof(uint64_t);
    const int iters = 4;

    // 预热
    #pragma omp parallel
    {
        bind_cpus(thread_cpus);
        #pragma omp for schedule(static)
        for (size_t i = 0; i < count; ++i) buf[i] = i ^ 0x9e3779b97f4a7c15ULL;
    }

    // 测量顺序写带宽
    auto w0 = std::chrono::steady_clock::now();
    for (int it = 0; it < iters; ++it) {
        uint64_t seed = static_cast<uint64_t>(it) + 1;
        #pragma omp parallel for schedule(static)
        for (size_t i = 0; i < count; ++i) {
            buf[i] = seed + i;
        }
    }
    auto w1 = std::chrono::steady_clock::now();
    double write_sec = std::chrono::duration<double>(w1 - w0).count();

    // 测量顺序读带宽
    uint64_t sink = 0;
    auto r0 = std::chrono::steady_clock::now();
    for (int it = 0; it < iters; ++it) {
        uint64_t acc = 0;
        #pragma omp parallel for reduction(+:acc) schedule(static)
        for (size_t i = 0; i < count; ++i) {
            acc += buf[i];
        }
        sink ^= acc;
    }
    auto r1 = std::chrono::steady_clock::now();
    double read_sec = std::chrono::duration<double>(r1 - r0).count();
    if (sink == 42ULL) std::fprintf(stderr, "%llu", static_cast<unsigned long long>(sink));

    munmap(buf, bytes);
    double total_gb = (static_cast<double>(bytes) * iters) / 1e9;
    double read_gbps = total_gb / (read_sec > 1e-6 ? read_sec : 1e-6);
    double write_gbps = total_gb / (write_sec > 1e-6 ? write_sec : 1e-6);
    std::printf("{\"read\": %.2f, \"write\": %.2f}\n", read_gbps, write_gbps);
    return 0;
}

static std::string select_writable_bench_file(const std::string& mount_path) {
    std::string suffix = "/.labops_io_bench_" + std::to_string(getpid()) + ".dat";
    std::string direct = (mount_path == "/" ? "" : mount_path) + suffix;
    int fd = open(direct.c_str(), O_CREAT | O_RDWR | O_TRUNC, 0600);
    if (fd >= 0) {
        close(fd);
        return direct;
    }
    struct stat mount_st {};
    if (stat(mount_path.c_str(), &mount_st) == 0) {
        const char* fallbacks[] = {"/tmp", std::getenv("HOME")};
        for (const char* fb : fallbacks) {
            if (!fb) continue;
            struct stat fb_st {};
            if (stat(fb, &fb_st) == 0 && fb_st.st_dev == mount_st.st_dev) {
                std::string candidate = std::string(fb) + suffix;
                int cfd = open(candidate.c_str(), O_CREAT | O_RDWR | O_TRUNC, 0600);
                if (cfd >= 0) {
                    close(cfd);
                    return candidate;
                }
            }
        }
    }
    return "";
}

static int run_disk_bench(const char* mount_point) {
    signal(SIGINT, cleanup_handler);
    signal(SIGTERM, cleanup_handler);
    std::string path = select_writable_bench_file(mount_point);
    if (path.empty()) {
        std::fprintf(stderr, "no writable directory on mount %s\n", mount_point);
        return 2;
    }
    g_cleanup_file = path;

    const size_t block = 4ULL * 1024 * 1024;
    const size_t total_bytes = 512ULL * 1024 * 1024;
    const size_t blocks = total_bytes / block;

    void* aligned_buf = nullptr;
    if (posix_memalign(&aligned_buf, 4096, block) != 0 || !aligned_buf) {
        unlink(path.c_str());
        return 1;
    }
    std::memset(aligned_buf, 0x5A, block);

    int flags = O_CREAT | O_RDWR | O_TRUNC;
#ifdef O_DIRECT
    int fd = open(path.c_str(), flags | O_DIRECT, 0600);
    bool direct_io = (fd >= 0);
    if (fd < 0) fd = open(path.c_str(), flags, 0600);
#else
    int fd = open(path.c_str(), flags, 0600);
    bool direct_io = false;
#endif
    if (fd < 0) {
        std::free(aligned_buf);
        unlink(path.c_str());
        return 1;
    }

    auto w0 = std::chrono::steady_clock::now();
    for (size_t i = 0; i < blocks; ++i) {
        ssize_t n = write(fd, aligned_buf, block);
        if (n != static_cast<ssize_t>(block)) break;
    }
    fdatasync(fd);
    auto w1 = std::chrono::steady_clock::now();
    if (!direct_io) {
#ifdef POSIX_FADV_DONTNEED
        posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);
#endif
    }
    lseek(fd, 0, SEEK_SET);

    auto r0 = std::chrono::steady_clock::now();
    for (size_t i = 0; i < blocks; ++i) {
        ssize_t n = read(fd, aligned_buf, block);
        if (n <= 0) break;
    }
    auto r1 = std::chrono::steady_clock::now();

    close(fd);
    unlink(path.c_str());
    g_cleanup_file.clear();
    std::free(aligned_buf);

    double mb = static_cast<double>(total_bytes) / (1024.0 * 1024.0);
    double w_sec = std::chrono::duration<double>(w1 - w0).count();
    double r_sec = std::chrono::duration<double>(r1 - r0).count();
    std::printf("{\"read\": %.0f, \"write\": %.0f}\n", mb / (r_sec > 1e-6 ? r_sec : 1e-6), mb / (w_sec > 1e-6 ? w_sec : 1e-6));
    return 0;
}

int main(int argc, char** argv) {
    if (argc < 3) return 1;
    std::string mode(argv[1]);
    if (mode == "numa-local" && argc >= 4) {
        return run_numa_bench(std::stoi(argv[2]), parse_cpus(argv[3]));
    }
    if (mode == "numa-pair" && argc >= 5) {
        return run_numa_bench(std::stoi(argv[4]), parse_cpus(argv[3]));
    }
    if (mode == "disk") {
        return run_disk_bench(argv[2]);
    }
    return 1;
}
