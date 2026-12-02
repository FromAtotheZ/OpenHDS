/* See reboot.h. Device only: the host tests supply a patch_reboot that counts calls.
 *
 * What a core-only reset would do and the bootloader relies on is done by hand: no interrupt can
 * fire (SysTick off, every NVIC line disabled and its pending bit cleared, pending SysTick and
 * PendSV cleared), the vector table is the bootloader's, the stack pointer is its initial one, and
 * the core runs privileged on the main stack. Peripherals keep their state; the bootloader's
 * SystemInit sets the clocks up again and its start code re-arms the watchdog.
 */
#include <stdint.h>
#include "reboot.h"

#define REG(a) (*(volatile uint32_t *)(a))
#define BOOT_VECTORS 0x08000000u

void patch_reboot(void)
{
    __asm volatile ("cpsid i");
    REG(0x40003000u) = 0xAAAAu;                   /* FWDGT_CTL: a full watchdog period for the bootloader's start */
    REG(0xE000E010u) = 0;                         /* SysTick off */
    for (uint32_t i = 0; i < 8; i++) {
        REG(0xE000E180u + 4 * i) = 0xFFFFFFFFu;   /* NVIC: disable every line */
        REG(0xE000E280u + 4 * i) = 0xFFFFFFFFu;   /* and clear what is pending */
    }
    REG(0xE000ED04u) = (1u << 25) | (1u << 27);   /* ICSR: clear pending SysTick and PendSV */
    REG(0xE000ED08u) = BOOT_VECTORS;              /* VTOR */
    uint32_t sp = REG(BOOT_VECTORS), pc = REG(BOOT_VECTORS + 4);
    __asm volatile (
        "msr control, %[zero]\n"                  /* privileged, main stack, no FP context */
        "isb\n"
        "msr msp, %[sp]\n"
        "cpsie i\n"
        "bx %[pc]\n"
        : : [zero] "r" (0u), [sp] "r" (sp), [pc] "r" (pc));
    __builtin_unreachable();
}
