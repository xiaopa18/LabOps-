// LabOps 内置 GPU 单卡算力/显存带宽与跨卡 P2P 通信微基准套件
// 编译命令: nvcc -O3 gpu_bench.cu -lcublas -o labops_gpu_bench
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <cuda_fp16.h>
#include <cuda_runtime.h>
#include <cublas_v2.h>

#define CHECK_CUDA(expr)                                                       \
    do {                                                                       \
        cudaError_t err = (expr);                                              \
        if (err != cudaSuccess) {                                              \
            std::fprintf(stderr, "CUDA error: %s\n", cudaGetErrorString(err)); \
            return 1;                                                          \
        }                                                                      \
    } while (0)

#define CHECK_CUBLAS(expr)                                                     \
    do {                                                                       \
        cublasStatus_t st = (expr);                                            \
        if (st != CUBLAS_STATUS_SUCCESS) {                                     \
            std::fprintf(stderr, "cuBLAS error: %d\n", static_cast<int>(st));  \
            return 1;                                                          \
        }                                                                      \
    } while (0)

static int run_single_gpu(int gpu_id) {
    CHECK_CUDA(cudaSetDevice(gpu_id));
    cublasHandle_t handle;
    if (cublasCreate(&handle) != CUBLAS_STATUS_SUCCESS) return 1;

    const int n = 4096;
    const size_t elems = static_cast<size_t>(n) * n;
    float *d_a32 = nullptr, *d_b32 = nullptr, *d_c32 = nullptr;
    __half *d_a16 = nullptr, *d_b16 = nullptr;

    CHECK_CUDA(cudaMalloc(&d_a32, elems * sizeof(float)));
    CHECK_CUDA(cudaMalloc(&d_b32, elems * sizeof(float)));
    CHECK_CUDA(cudaMalloc(&d_c32, elems * sizeof(float)));
    CHECK_CUDA(cudaMalloc(&d_a16, elems * sizeof(__half)));
    CHECK_CUDA(cudaMalloc(&d_b16, elems * sizeof(__half)));
    CHECK_CUDA(cudaMemset(d_a32, 1, elems * sizeof(float)));
    CHECK_CUDA(cudaMemset(d_b32, 1, elems * sizeof(float)));
    CHECK_CUDA(cudaMemset(d_a16, 1, elems * sizeof(__half)));
    CHECK_CUDA(cudaMemset(d_b16, 1, elems * sizeof(__half)));

    cudaEvent_t ev_start, ev_stop;
    CHECK_CUDA(cudaEventCreate(&ev_start));
    CHECK_CUDA(cudaEventCreate(&ev_stop));

    const float alpha = 1.0f, beta = 0.0f;
    // FP32 GEMM
    CHECK_CUBLAS(cublasGemmEx(handle, CUBLAS_OP_N, CUBLAS_OP_N, n, n, n, &alpha,
                 d_a32, CUDA_R_32F, n, d_b32, CUDA_R_32F, n, &beta, d_c32, CUDA_R_32F, n,
                 CUDA_R_32F, CUBLAS_GEMM_DEFAULT));
    CHECK_CUDA(cudaDeviceSynchronize());

    const int iters32 = 6;
    CHECK_CUDA(cudaEventRecord(ev_start));
    for (int i = 0; i < iters32; ++i) {
        CHECK_CUBLAS(cublasGemmEx(handle, CUBLAS_OP_N, CUBLAS_OP_N, n, n, n, &alpha,
                     d_a32, CUDA_R_32F, n, d_b32, CUDA_R_32F, n, &beta, d_c32, CUDA_R_32F, n,
                     CUDA_R_32F, CUBLAS_GEMM_DEFAULT));
    }
    CHECK_CUDA(cudaEventRecord(ev_stop));
    CHECK_CUDA(cudaEventSynchronize(ev_stop));
    float ms32 = 1.0f;
    CHECK_CUDA(cudaEventElapsedTime(&ms32, ev_start, ev_stop));
    double flops = 2.0 * static_cast<double>(n) * n * n;
    double fp32_tflops = (flops * iters32) / ((ms32 > 1e-4f ? ms32 : 1e-4f) * 1e9);

    // FP16 Tensor Core GEMM
    CHECK_CUBLAS(cublasGemmEx(handle, CUBLAS_OP_N, CUBLAS_OP_N, n, n, n, &alpha,
                 d_a16, CUDA_R_16F, n, d_b16, CUDA_R_16F, n, &beta, d_c32, CUDA_R_32F, n,
                 CUDA_R_32F, CUBLAS_GEMM_DEFAULT_TENSOR_OP));
    CHECK_CUDA(cudaDeviceSynchronize());

    const int iters16 = 12;
    CHECK_CUDA(cudaEventRecord(ev_start));
    for (int i = 0; i < iters16; ++i) {
        CHECK_CUBLAS(cublasGemmEx(handle, CUBLAS_OP_N, CUBLAS_OP_N, n, n, n, &alpha,
                     d_a16, CUDA_R_16F, n, d_b16, CUDA_R_16F, n, &beta, d_c32, CUDA_R_32F, n,
                     CUDA_R_32F, CUBLAS_GEMM_DEFAULT_TENSOR_OP));
    }
    CHECK_CUDA(cudaEventRecord(ev_stop));
    CHECK_CUDA(cudaEventSynchronize(ev_stop));
    float ms16 = 1.0f;
    CHECK_CUDA(cudaEventElapsedTime(&ms16, ev_start, ev_stop));
    double fp16_tflops = (flops * iters16) / (ms16 * 1e9);

    // 显存带宽 (Device-to-Device Copy 512 MiB)
    const size_t bw_bytes = 256ULL * 1024 * 1024;
    void *d_src = nullptr, *d_dst = nullptr;
    CHECK_CUDA(cudaMalloc(&d_src, bw_bytes));
    CHECK_CUDA(cudaMalloc(&d_dst, bw_bytes));
    CHECK_CUDA(cudaMemcpy(d_dst, d_src, bw_bytes, cudaMemcpyDeviceToDevice));
    const int bw_iters = 16;
    CHECK_CUDA(cudaEventRecord(ev_start));
    for (int i = 0; i < bw_iters; ++i) {
        CHECK_CUDA(cudaMemcpyAsync(d_dst, d_src, bw_bytes, cudaMemcpyDeviceToDevice));
    }
    CHECK_CUDA(cudaEventRecord(ev_stop));
    CHECK_CUDA(cudaEventSynchronize(ev_stop));
    float ms_bw = 1.0f;
    CHECK_CUDA(cudaEventElapsedTime(&ms_bw, ev_start, ev_stop));
    // 一次 D2D 拷贝含 1 读 + 1 写
    double mem_bw_gbps = (2.0 * bw_bytes * bw_iters) / (ms_bw * 1e6);

    cudaFree(d_src);
    cudaFree(d_dst);
    cudaFree(d_a32);
    cudaFree(d_b32);
    cudaFree(d_c32);
    cudaFree(d_a16);
    cudaFree(d_b16);
    cudaEventDestroy(ev_start);
    cudaEventDestroy(ev_stop);
    cublasDestroy(handle);

    std::printf("{\"fp32\": %.1f, \"fp16\": %.1f, \"bw\": %.1f}\n", fp32_tflops, fp16_tflops, mem_bw_gbps);
    return 0;
}

static int run_pair_gpu(int src_gpu, int dst_gpu) {
    const size_t bytes = 256ULL * 1024 * 1024;
    void *d_src = nullptr, *d_dst = nullptr;
    CHECK_CUDA(cudaSetDevice(src_gpu));
    CHECK_CUDA(cudaMalloc(&d_src, bytes));
    CHECK_CUDA(cudaMemset(d_src, 0x3C, bytes));

    CHECK_CUDA(cudaSetDevice(dst_gpu));
    CHECK_CUDA(cudaMalloc(&d_dst, bytes));

    int can_access = 0;
    CHECK_CUDA(cudaDeviceCanAccessPeer(&can_access, src_gpu, dst_gpu));
    CHECK_CUDA(cudaSetDevice(src_gpu));
    if (can_access) {
        cudaError_t pe = cudaDeviceEnablePeerAccess(dst_gpu, 0);
        if (pe != cudaSuccess && pe != cudaErrorPeerAccessAlreadyEnabled) {
            cudaGetLastError();
        }
    }

    cudaStream_t stream;
    cudaEvent_t ev_start, ev_stop;
    CHECK_CUDA(cudaStreamCreate(&stream));
    CHECK_CUDA(cudaEventCreate(&ev_start));
    CHECK_CUDA(cudaEventCreate(&ev_stop));

    CHECK_CUDA(cudaMemcpyPeerAsync(d_dst, dst_gpu, d_src, src_gpu, bytes, stream));
    CHECK_CUDA(cudaStreamSynchronize(stream));

    const int iters = 16;
    CHECK_CUDA(cudaEventRecord(ev_start, stream));
    for (int i = 0; i < iters; ++i) {
        CHECK_CUDA(cudaMemcpyPeerAsync(d_dst, dst_gpu, d_src, src_gpu, bytes, stream));
    }
    CHECK_CUDA(cudaEventRecord(ev_stop, stream));
    CHECK_CUDA(cudaEventSynchronize(ev_stop));
    float ms = 1.0f;
    CHECK_CUDA(cudaEventElapsedTime(&ms, ev_start, ev_stop));
    double bw_gbps = (static_cast<double>(bytes) * iters) / (ms * 1e6);

    cudaEventDestroy(ev_start);
    cudaEventDestroy(ev_stop);
    cudaStreamDestroy(stream);
    cudaFree(d_src);
    CHECK_CUDA(cudaSetDevice(dst_gpu));
    cudaFree(d_dst);

    std::printf("{\"bandwidth\": %.1f, \"p2p\": %s}\n", bw_gbps, can_access ? "true" : "false");
    return 0;
}

int main(int argc, char** argv) {
    if (argc < 3) return 1;
    std::string mode(argv[1]);
    if (mode == "single") {
        return run_single_gpu(std::stoi(argv[2]));
    }
    if (mode == "pair" && argc >= 4) {
        return run_pair_gpu(std::stoi(argv[2]), std::stoi(argv[3]));
    }
    return 1;
}
