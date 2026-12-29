/* SPDX-License-Identifier: MIT */
#ifndef YUDI_TURNIP_A730_H
#define YUDI_TURNIP_A730_H

#include <IOKit/IOTypes.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
class IOService;
class IOUserClient;
class OSDictionary;
class NativeAdrenoRing;
struct NativeAdrenoGpuBuffer;
#ifndef GPU_HOST_TEST
#include <mach/mach_types.h>
#endif

struct YudiTurnipHw {
    NativeAdrenoRing *ring0;
    volatile uint8_t *smmuBase;
    size_t smmuBytes;
    uint64_t cb0Offset;
    unsigned asid;
    const NativeAdrenoGpuBuffer *buffers;   /* at least 5 entries: sqe, ring0, memptrs0, pwrup, scratch */
    volatile uint32_t *memptrsCpu;          /* CPU WC mapping of buffers[2] (memptrs0): [0]=rptr, [1]=fence */
    volatile uint32_t *scratchCpu;          /* CPU WC mapping of buffers[4] (scratch) */
    uint32_t (*gpuRd)(uint32_t regDword);
    void (*gpuWr)(uint32_t regDword, uint32_t value);
    uint32_t chipId;
    uint32_t hbb;
    bool ioCoherent;
    bool irqAttached;
    void (*onPlaced)(void);
};

extern "C" {
#endif

bool yudi_turnip_wanted(void);
bool yudi_turnip_active(void);
uint32_t yudi_turnip_submit_count(void);
bool yudi_turnip_surface_ready(const void *surface);
void yudi_turnip_register_display_wake(void (*cb)(void *), void *ctx);
void yudi_turnip_arm_display_wake(void);
void yudi_turnip_disarm_display_wake(void);
void yudi_turnip_irq(uint32_t rbbmStatus);
size_t yudi_turnip_describe(char *out, size_t cap);

#ifdef __cplusplus
IOReturn yudi_turnip_start(const YudiTurnipHw *hw, IOService *accelerator);
IOReturn yudi_turnip_new_user_client(IOService *provider, task_t task, void *security, uint32_t type,
                                     OSDictionary *properties, IOUserClient **handler);
}
#endif

#endif /* YUDI_TURNIP_A730_H */
