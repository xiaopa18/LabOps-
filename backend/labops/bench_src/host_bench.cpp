// LabOps 内置单机 CPU/NUMA 内存带宽与磁盘顺序读写微基准套件
// 编译命令: g++ -O3 -fopenmp -pthread host_bench.cpp -o labops_host_bench
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include <cerrno>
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

static bool bind_cpus(const std::vector<int>& cpus) {
    if (cpus.empty()) return true;
    cpu_set_t mask;
    CPU_ZERO(&mask);
    int valid = 0;
    for (int c : cpus) {
        if (c >= 0 && c < CPU_SETSIZE) {
            CPU_SET(c, &mask);
            ++valid;
        }
    }
    if (valid == 0) return false;
    return sched_setaffinity(0, sizeof(mask), &mask) == 0;
}

static void* alloc_on_numa(size_t bytes, int node_id) {
    void* ptr = mmap(nullptr, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (ptr == MAP_FAILED) return nullptr;
    if (node_id >= 0 && node_id < 64) {
        unsigned long nodemask = (1UL << node_id);
#ifdef SYS_mbind
        if (syscall(SYS_mbind, ptr, bytes, MPOL_BIND, &nodemask, 64, 0) != 0) {
            munmap(ptr, bytes);
            return nullptr;
        }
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
    if (!bind_cpus(thread_cpus)) {
        std::fprintf(stderr, "sched_setaffinity failed\n");
        return 1;
    }
#ifdef _OPENMP
    if (!thread_cpus.empty()) {
        omp_set_num_threads(static_cast<int>(thread_cpus.size()));
    }
#endif
    const size_t bytes = 512ULL * 1024 * 1024;
    uint64_t* buf = static_cast<uint64_t*>(alloc_on_numa(bytes, mem_node));
    if (!buf) {
        std::fprintf(stderr, "numa allocation/mbind failed\n");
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

static int open_exclusive_temp_in_dir(const std::string& dir_path, std::string& created_path) {
    std::string base = dir_path;
    while (base.size() > 1 && base.back() == '/') {
        base.pop_back();
    }
    std::string tmpl = (base == "/" ? "" : base) + "/.labops_io_bench_XXXXXX";
    std::vector<char> mutable_tmpl(tmpl.begin(), tmpl.end());
    mutable_tmpl.push_back('\0');
    // mkostemp 以 O_RDWR | O_CREAT | O_EXCL (0600) 独占创建随机临时文件，不跟随符号链接且绝不截断已有文件
    int fd = mkostemp(mutable_tmpl.data(), O_CLOEXEC);
    if (fd >= 0) {
        created_path.assign(mutable_tmpl.data());
        return fd;
    }
    return -1;
}

static int create_exclusive_bench_file(const std::string& mount_path, std::string& out_path) {
    int fd = open_exclusive_temp_in_dir(mount_path, out_path);
    if (fd >= 0) {
        return fd;
    }
    struct stat mount_st {};
    if (stat(mount_path.c_str(), &mount_st) == 0) {
        const char* fallbacks[] = {"/tmp", std::getenv("HOME")};
        for (const char* fb : fallbacks) {
            if (!fb || !*fb) continue;
            struct stat fb_st {};
            if (stat(fb, &fb_st) == 0 && fb_st.st_dev == mount_st.st_dev) {
                int cfd = open_exclusive_temp_in_dir(fb, out_path);
                if (cfd >= 0) {
                    return cfd;
                }
            }
        }
    }
    out_path.clear();
    return -1;
}

static bool write_block_full(int fd, const uint8_t* data, size_t block_bytes, size_t& transferred) {
    size_t done = 0;
    while (done < block_bytes) {
        ssize_t n = write(fd, data + done, block_bytes - done);
        if (n < 0) {
            if (errno == EINTR) continue;
            return false;
        }
        if (n == 0) {
            return false;
        }
        done += static_cast<size_t>(n);
        transferred += static_cast<size_t>(n);
    }
    return true;
}

static bool read_block_full(int fd, uint8_t* data, size_t block_bytes, size_t& transferred) {
    size_t done = 0;
    while (done < block_bytes) {
        ssize_t n = read(fd, data + done, block_bytes - done);
        if (n < 0) {
            if (errno == EINTR) continue;
            return false;
        }
        if (n == 0) {
            // 提前到达 EOF，说明读取不完整
            return false;
        }
        done += static_cast<size_t>(n);
        transferred += static_cast<size_t>(n);
    }
    return true;
}

static int run_disk_bench(const char* mount_point) {
    signal(SIGINT, cleanup_handler);
    signal(SIGTERM, cleanup_handler);
    std::string path;
    int fd = create_exclusive_bench_file(mount_point, path);
    if (fd < 0 || path.empty()) {
        std::fprintf(stderr, "no writable directory on mount %s\n", mount_point);
        return 2;
    }
    g_cleanup_file = path;

    const size_t block = 4ULL * 1024 * 1024;
    const size_t total_bytes = 512ULL * 1024 * 1024;
    const size_t blocks = total_bytes / block;

    void* aligned_buf = nullptr;
    if (posix_memalign(&aligned_buf, 4096, block) != 0 || !aligned_buf) {
        close(fd);
        unlink(path.c_str());
        g_cleanup_file.clear();
        return 1;
    }
    std::memset(aligned_buf, 0x5A, block);

    bool direct_io = false;
#ifdef O_DIRECT
    int cur_flags = fcntl(fd, F_GETFL);
    if (cur_flags != -1 && fcntl(fd, F_SETFL, cur_flags | O_DIRECT) == 0) {
        direct_io = true;
    }
#endif

    auto abort_bench = [&](const char* reason, int code) -> int {
        std::fprintf(stderr, "disk bench failed: %s (errno=%d)\n", reason, errno);
        close(fd);
        unlink(path.c_str());
        g_cleanup_file.clear();
        std::free(aligned_buf);
        return code;
    };

    size_t actual_written = 0;
    auto w0 = std::chrono::steady_clock::now();
    for (size_t i = 0; i < blocks; ++i) {
        if (!write_block_full(fd, static_cast<const uint8_t*>(aligned_buf), block, actual_written)) {
            if (direct_io && i == 0 && actual_written == 0 && errno == EINVAL) {
                // 某些文件系统在 fcntl 开启 O_DIRECT 后首次 write 返回 EINVAL，安全退回普通缓存写
                int base_flags = fcntl(fd, F_GETFL);
                if (base_flags != -1 && fcntl(fd, F_SETFL, base_flags & ~O_DIRECT) == 0) {
                    direct_io = false;
                    w0 = std::chrono::steady_clock::now();
                    if (write_block_full(fd, static_cast<const uint8_t*>(aligned_buf), block, actual_written)) {
                        continue;
                    }
                }
            }
            return abort_bench("incomplete or failed write", 3);
        }
    }
    if (fdatasync(fd) != 0) {
        return abort_bench("fdatasync failed", 3);
    }
    auto w1 = std::chrono::steady_clock::now();
    if (actual_written != total_bytes) {
        return abort_bench("written byte count mismatch", 3);
    }

    if (!direct_io) {
#ifdef POSIX_FADV_DONTNEED
        posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);
#endif
    }
    if (lseek(fd, 0, SEEK_SET) == static_cast<off_t>(-1)) {
        return abort_bench("lseek failed", 3);
    }

    size_t actual_read = 0;
    auto r0 = std::chrono::steady_clock::now();
    for (size_t i = 0; i < blocks; ++i) {
        if (!read_block_full(fd, static_cast<uint8_t*>(aligned_buf), block, actual_read)) {
            return abort_bench("incomplete or failed read", 3);
        }
    }
    auto r1 = std::chrono::steady_clock::now();
    if (actual_read != actual_written) {
        return abort_bench("read byte count mismatch", 3);
    }

    close(fd);
    unlink(path.c_str());
    g_cleanup_file.clear();
    std::free(aligned_buf);

    double w_mb = static_cast<double>(actual_written) / (1024.0 * 1024.0);
    double r_mb = static_cast<double>(actual_read) / (1024.0 * 1024.0);
    double w_sec = std::chrono::duration<double>(w1 - w0).count();
    double r_sec = std::chrono::duration<double>(r1 - r0).count();
    if (w_sec <= 0.0 || r_sec <= 0.0) {
        std::fprintf(stderr, "invalid benchmark duration\n");
        return 3;
    }
    std::printf("{\"read\": %.0f, \"write\": %.0f}\n", r_mb / r_sec, w_mb / w_sec);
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
