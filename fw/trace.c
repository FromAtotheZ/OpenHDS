/* FPGA register write tracer (diagnostic).
 *
 * tools/build_patch.py points the firmware's four FPGA write helpers at these functions. Each
 * performs exactly the bus writes of the original helper; while `trace_magic` holds TRACE_MAGIC
 * (written by the debugger, tools/fpga_trace.py) it also keeps a shadow table: the last value
 * written to every register and an 8-bit write counter.
 *
 * The shadow lives in the data buffer of the firmware's file object (FW_FILE_SCRATCH + 64, so the
 * FIL header stays zero and the object still looks closed). A decode Run borrows the same buffer
 * and switches tracing off first.
 */
#include <stdint.h>
#include "fw_api.h"

#define TRACE_MAGIC 0x7ACE0001u
#define FPGA(reg)   (*(volatile uint16_t *)(0x60000000u + (uint32_t)(reg) * 0x20000u))

typedef struct {
    uint16_t val[256];
    uint8_t  cnt[256];
} shadow_t;
#define SHADOW ((volatile shadow_t *)((uint8_t *)FW_FILE_SCRATCH + 64))

uint32_t trace_magic;              /* RAM above the SP: random at power-on, 2^-32 to match */

static void put(uint32_t reg, uint32_t v)
{
    FPGA(reg) = (uint16_t)v;
    if (trace_magic == TRACE_MAGIC && reg < 256) {
        SHADOW->val[reg] = (uint16_t)v;
        SHADOW->cnt[reg]++;
    }
}

/* FUN_0801561A and FUN_0801566C: (reg, value) */
void trace_w16(uint32_t reg, uint32_t v)
{
    put(reg, v);
}

/* FUN_08015626: (reg, 32-bit value) -> reg, reg+1 */
void trace_w32(uint32_t reg, uint32_t v)
{
    put(reg, v);
    put(reg + 1, v >> 16);
}

/* FUN_08015644: (reg, 64-bit value in r2:r3) -> reg, reg+1, reg+2 (48 bits) */
void trace_w48(uint32_t reg, uint64_t v)
{
    put(reg, (uint32_t)v);
    put(reg + 1, (uint32_t)(v >> 16));
    put(reg + 2, (uint32_t)(v >> 32));
}
