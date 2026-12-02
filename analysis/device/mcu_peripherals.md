# HDS2202S (app V2.5.1) — MCU peripherals and board wiring

GD32F303VET6, LQFP100, 512 KB flash / 64 KB RAM (device-info block in `backups/mcu_after_v2.5.1/device_info.bin`
reads flash 0x0200 KB, SRAM 0x0040 KB, so the 64 KB question in NOTES.md is settled). App linked at 0x0800C800.
Static analysis of `extracted/mcu_app.bin` only. The bootloader side is in `analysis/device/bootloader.md`;
the FPGA register map is in `analysis/fpga_map.md`.

Evidence: **code** = seen in the function at the given address (decompile and/or disassembly; call arguments
recovered from the disassembly where Ghidra dropped them). **inferred** = reasoning from code, part numbers or
naming, not seen directly. "boot 0x0800xxxx" = bootloader address.

The firmware uses the GigaDevice standard peripheral library. Helper functions used throughout:
`gpio_init(port, mode, speed, pin)` = `FUN_0803BF8C`, `gpio_bit_set` (BOP) = `FUN_0803BF88`,
`gpio_bit_reset` (BC) = `FUN_0803BF84`, `gpio_input_bit_get` = `FUN_0803C048`,
`rcu_periph_clock_enable` = `FUN_0803FE00`, `nvic_irq_enable` = `FUN_0803E260`, `delay_ms` (SysTick) = `FUN_080304D0`,
busy-wait "ms" loop (12000 iterations, uncalibrated) = `FUN_08041950`.
GPIO mode codes: 0x00 AIN, 0x04 floating input, 0x28 input pull-down, 0x48 input pull-up, 0x10 push-pull out,
0x14 open-drain out, 0x18 AF push-pull. Speed: 2 = 2 MHz, 3 = 50 MHz.

---

## 1. Peripheral summary

| Peripheral | Used? | Configuration | Purpose | Evidence |
|---|---|---|---|---|
| RCU | yes | HXTAL 12 MHz → PLL 120 MHz; AHB 120, APB2 120, APB1 60, ADC 10, USB 48 MHz | clock tree (§2) | code `FUN_0804290C`, `FUN_0803FC34`, `FUN_0803FE60` |
| PMU | yes | LDO voltage scale high (LDOVS=11), high-drive mode on (HDEN+HDS) | needed for 120 MHz. No sleep/standby; no WFI/WFE anywhere in the image | code `FUN_0804290C`; WFI grep = 0 |
| SysTick | yes | HCLK/120000 = **1 kHz**, priority 15 (lowest) | all timing: 15 software countdowns + key-matrix scan (§6.5) | code `FUN_08042A80`, handler `0x0801FFBA` → `FUN_080304E4` |
| EXMC | yes | NOR/SRAM bank 0 region 0 (NE0, 0x60000000), SRAM type, 16-bit, non-muxed, async mode 1, write enabled. ASET 5, DSET 10, BUSLAT 2 HCLK (AHLD 2, unused in mode 1). SNCTL0 = 0x00001091, SNTCFG0 = 0x00010914, SNWTCFG0 = 0x0FFFFFFF | FPGA register bus, reg `r` at `0x60000000 + r*0x20000` (A16–A23 = reg number) | code `FUN_08037670`, `FUN_080376E4`, `FUN_080376CE` |
| SPI0 | yes | master, mode 0, 8-bit MSB first, soft NSS, PCLK2/8 = **15 MHz**, polled, no DMA | **GD25Q64 (U2), FatFs drive `1:/`** and the USB mass-storage LUN | code `FUN_0801C8E8`, flash cmds `FUN_08041A28`…`FUN_08041CFC` |
| SPI1 | rarely | same settings, PCLK1/8 = **7.5 MHz**; pins left floating at boot | **GD25Q16E FPGA config flash (U5)**: app only reads it (cmd 0x03) to compute the "Checksum"; the bootloader programs it | code `FUN_080394DC` (float), `FUN_0801C860`, `FUN_08041984`, `FUN_0802FEA4` |
| USART0 | yes | **115200 8N1** (only baud/RX/TX set, rest reset default), RX interrupt, TX polled | **serial SCPI console** on PA9/PA10: same command queue as USB, replies sent back to the UART | code `FUN_0802EA14`, ISR `0x08021C84`, TX `FUN_08021F08` |
| USART1 | yes | **9600 8N1**, RX interrupt enabled only in DMM mode | DMM chip U56 (§7) | code `FUN_0802EA60`, ISR `0x08021D08`, TX `FUN_08021F5C`, main `0x0803D498` |
| USART2, UART3, UART4 | no | only appear in the library's deinit/baud switch | — | code `FUN_08042FD0`, `FUN_08043074` |
| ADC0 | yes | inserted group, scan, 2 ranks: rank 0 = IN15 (PC5), rank 1 = IN13 (PC3); 71.5-cycle sample, SW trigger, polled EOIC, right-aligned 12-bit, calibrated at init; ADCCLK 10 MHz (8.4 µs/channel) | PC5 = battery voltage, PC3 = drift sensor for "Zero_K" offset compensation (§6.4) | code `FUN_08028174`, readers `FUN_080401A8` (IDATA0), `FUN_08040374` (IDATA1) |
| ADC1, ADC2 | no | — | — | no clock enable, no register access |
| USBD (FS device) | yes | 48 MHz = PLL/2.5; only IRQ 20 (USBD_LP); USBD_CTL = 0x9F00 (CTR, WKUP, SUSP, RESET, SOF, ESOF) | SCPI device 5345:1234 or MSC 28E9:0285 (§4.6) | code `FUN_08021DF4`, `FUN_08021E8C`, `FUN_08043310`, ISR `FUN_08043ED0` |
| FWDGT | yes (kick only) | configured by the **bootloader**: IRC40K /256, RLD 3000 ≈ **19.2 s** (12.8–25.6 s over the IRC40K tolerance). Option byte USER = 0xFF, so it is a software-started watchdog | reset guard. App writes only FWDGT_CTL = 0xAAAA | app `FUN_080394CC`; boot 0x08003D4C/0x08003DF2 |
| FMC | yes | page erase/program; option-byte SPC write | settings/calibration pages 0x0807D000 and 0x0807D800–0x0807FFFF; **`:SECurity ON/OFF` writes OB_SPC** (§4.8) | code `FUN_08038EAC`, `FUN_0804069C`, `FUN_080155CC`, `FUN_0803E34C` |
| NVIC | yes | vectors used: SysTick, USART0 (IRQ 37), USART1 (IRQ 38), USBD_LP (IRQ 20). Priority group 0x600 (1 pre-emption bit) set at USB init. USART0/1 priority byte 0x00, USB 0x80, SysTick 0xF0 | — | vector table @0x0800C800; `FUN_0803E260`, `FUN_0803E324`, `FUN_08019EE0` |
| TIMER0–7 | **no** | no RCU enable, no register access, no vectors | backlight PWM and buzzer are FPGA registers 0xAD / 0xAB | code (RCU enable list §2.2) |
| DMA0/DMA1 | **no (confirmed)** | AHBEN DMA bits never set, no DMA register access, no DMA vectors. The literal-pool hits on 0x400203AF are float constants | — | code |
| I2C0/I2C1 | **no** | no clock enable, no register access, no bit-banged pins | the DMM board's K24C08 is not reachable from the MCU (inferred: it belongs to U56) | code + inferred |
| CRC, RTC, BKP, DAC, CAN, SDIO, CTC, WWDGT, EXTI, AFIO remap, DBG | no | — | CRC32 is computed in software (`FUN_080164D0`). No AFIO remap, so PA15/PB3/PB4 stay JTAG (JTDI/JTDO/NJTRST) | code |

---

## 2. Clock tree

### 2.1 Clocks
| Clock | Value | How | Evidence |
|---|---|---|---|
| HXTAL | 12 MHz | `rcu_clock_freq_get` hard-codes 12 MHz for HXTAL | code `FUN_0803FCA0` |
| PLL input | 6 MHz | CFG0 PLLSEL = HXTAL (bit16), PREDV0 = /2 (bit17); CFG1 = 0 (HXTAL, not IRC48M) | code `FUN_0804290C`, `SystemInit 0x0801FFC4` |
| PLL | ×20 → **120 MHz** | PLLMF = 0b1_0011 (CFG0 \|= 0x080C0000) | code `FUN_0804290C` |
| SYSCLK / HCLK (AHB) | 120 MHz | SCS = PLL, AHB /1 | code `FUN_0804290C`; `SystemCoreClock` (0x20000000) = 120 000 000 |
| APB2 (PCLK2) | 120 MHz | /1 → USART0, SPI0, ADC0, GPIO | code |
| APB1 (PCLK1) | 60 MHz | /2 (CFG0 \|= 0x400) → USART1, SPI1, USBD, PMU | code |
| ADCCLK | 10 MHz | APB2/12 (`rcu_adc_clock_config(5)`) | code `FUN_08028174` → `FUN_0803FC34(5)` |
| USB clock | 48 MHz | PLL/2.5 (USBDPSC = 0b10, `FUN_0803FE60(0x800000)`) | code `FUN_08021DF4` |
| SysTick | 1 kHz | LOAD = 119999, CTRL = 7 (HCLK, interrupt, enable) | code `FUN_08042A80` |
| FWDGT | IRC40K / 256 | bootloader | boot 0x08003DEC |
| FPU | on | SCB->CPACR \|= 0x00F00000 | code `SystemInit` |

Baud check: USART0 BAUD = 1042 → 115 163 baud (−0.03 %); USART1 BAUD = 6250 → exactly 9600 (inferred from `FUN_08042FD0` formula).
No flash wait-state setup: the GD32F30x needs none, but code above 256 KB (0x08040000+) runs from the slower flash region (inferred).

### 2.2 Peripheral clock enables (`rcu_periph_clock_enable` call sites — the complete list)
| Code | Enable bit | Peripheral | Caller(s) |
|---|---|---|---|
| 0x508 | AHBEN bit 8 | EXMC | `FUN_08037670` |
| 0x602–0x606 | APB2EN 2–6 | GPIOA–GPIOE | `FUN_080394DC`, `FUN_0803F420`, `FUN_0803D61C`, … |
| 0x609 | APB2EN 9 | ADC0 | `FUN_08028174` |
| 0x60C | APB2EN 12 | SPI0 | `FUN_0801C8E8` |
| 0x60E | APB2EN 14 | USART0 | `FUN_0802EA14` |
| 0x70E | APB1EN 14 | SPI1 | `FUN_0801C860` |
| 0x711 | APB1EN 17 | USART1 | `FUN_0802EA60` |
| 0x717 | APB1EN 23 | USBD | `FUN_08021DF4`, `FUN_08021E8C` |
| 0x71C (and direct write) | APB1EN 28 | PMU | `FUN_08021DF4`, `FUN_0804290C` |

Nothing else is ever enabled: no TIMER, DMA, I2C, SPI2, USART2, DAC, CRC, BKP, AFIO.

---

## 3. GPIO pin map

Every pin the app touches. "Init level" = what the code drives at start-up (OCTL is otherwise left as the bootloader
left it).

| Pin | Mode / speed | Init level | Purpose | Evidence |
|---|---|---|---|---|
| **PA0** | input pull-down | — | **Power key**, high = pressed. Short press with backlight off = wake; held ≥1.65 s = power off | code cfg `FUN_0803F3E4`; read `FUN_08042AD0`, `FUN_0803C3E4` |
| **PA1** | push-pull out, 2 MHz | **high** (latch) | **Power latch**, high = stay on. Driven low for every software power-off | code cfg `FUN_0803F420`, set `FUN_0803F444(1)` in `FUN_0803F400` |
| PA2 | AF push-pull, 50 MHz | — | USART1_TX → DMM chip U56 | code `FUN_080394DC` |
| PA3 | floating input | — | USART1_RX ← DMM chip | code `FUN_080394DC` |
| PA4 | push-pull out, 50 MHz | high | SPI0 chip select, GD25Q64 (U2) | code `FUN_0801C8E8` |
| PA5 / PA7 | AF push-pull, 50 MHz | — | SPI0 SCK / MOSI | code `FUN_0801C8E8` |
| PA6 | floating input | — | SPI0 MISO | code `FUN_0801C8E8` |
| PA9 | AF push-pull, 50 MHz | — | USART0_TX (serial SCPI console) | code `FUN_080394DC` |
| PA10 | floating input | — | USART0_RX | code `FUN_080394DC` |
| PA11 / PA12 | not configured | — | USB D− / D+ (the USBD peripheral owns them) | inferred |
| PA13 / PA14 | not configured | — | SWDIO / SWCLK (header CO4) | reset default |
| PA15, PB3, PB4 | not configured, no AFIO remap | — | JTDI / JTDO / NJTRST (CO4 pads TDI, TDO, TRST) | inferred from no remap |
| **PB0** | input pull-up | — | **Charger status**, low = charging. Forces battery level 0, suppresses the low-battery logic, passed to the battery icon as a "charging" flag | code cfg `FUN_08040450`; read `FUN_08042B70`; used `FUN_080401D8`, `FUN_080449DC` |
| **PB1** | push-pull out, 50 MHz | high 10 ms, then **low** | **USB D+ pull-up control, active low** (high = detached). Pulsed high on every USB (re)init so the host re-enumerates | code `FUN_08021DF4`/`FUN_08021E8C`; MSC path `FUN_0803F640` |
| PB5, PB6, PB7, PD6 | push-pull out, 2 MHz | set by DMM config | DMM front-end switch lines. The helper drives them **low for "1"** | code cfg `FUN_080394DC`; drive `FUN_080143BC` (PB5), `FUN_080143FC` (PB6), `FUN_0801441C` (PB7), `FUN_080143DC` (PD6) |
| PB8, PD3 | push-pull out, 2 MHz | set by DMM config | DMM front-end switch lines, driven **high for "1"** | code `FUN_0801443C` (PB8), `FUN_0801439C` (PD3) |
| **PB9** | push-pull out, 2 MHz | not set at init | **Run/Stop status output**: high = scope stopped / DMM Hold / generator output off; low = running / output on. Rewritten every display pass while the backlight is on. Likely the Run/Stop key LED (inferred) | code cfg `FUN_0804067C`; drive `FUN_08040610` from `FUN_0802E0A8` |
| PB12 | floating at boot → push-pull out 50 MHz, high | — | SPI1 chip select, GD25Q16E FPGA config flash (U5) | code `FUN_080394DC`, `FUN_0801C860` |
| PB13 / PB15 | floating at boot → AF push-pull | — | SPI1 SCK / MOSI | code same |
| PB14 | floating input | — | SPI1 MISO | code same |
| PC0, PC1, PC2, PC15 | alternate IPU input / open-drain out | low between scans | **Key matrix columns** 0–3 | code `FUN_0803CA6C`, `FUN_0803D61C` |
| PC14, PC13, PE1, PE0 | alternate IPU input / open-drain out | low between scans | **Key matrix rows** 0–3. PC14 and PC13 also carry one **direct key to GND** each (codes 9, 10) | code same |
| PC3 | analog (ADC IN13) | — | drift/temperature sensor input for the "Zero_K" offset correction (identity inferred) | code `FUN_08028174`, `FUN_08016544`, `FUN_08012F80` |
| **PC5** | analog (ADC IN15) | — | **Battery voltage** (through a divider, inferred) | code `FUN_08028174`, `FUN_080401A8`, `FUN_080401D8` |
| PD14, PD15, PD0, PD1 | AF push-pull, 50 MHz | — | EXMC D0, D1, D2, D3 | code `FUN_080394DC` (GPIOD 0xC703) |
| PE7–PE15 | AF push-pull, 50 MHz | — | EXMC D4–D12 | code (GPIOE 0xFF80) |
| PD8, PD9, PD10 | AF push-pull, 50 MHz | — | EXMC D13, D14, D15 | code (GPIOD 0xC703) |
| PD11, PD12, PD13 | AF push-pull, 50 MHz | — | EXMC A16, A17, A18 = FPGA reg bits 0–2 | code (GPIOD 0x3800) |
| PE3, PE4, PE5, PE6 | AF push-pull, 50 MHz | — | EXMC A19–A22 = reg bits 3–6 | code (GPIOE 0x7C) |
| PE2 | AF push-pull, 50 MHz | — | EXMC A23 = reg bit 7 | code (GPIOE 0x7C) |
| PD4 / PD5 | AF push-pull, 50 MHz | — | EXMC NOE / NWE | code (GPIOD 0x30) |
| PD7 | AF push-pull, 50 MHz | — | EXMC NE0 = FPGA chip select | code (GPIOD 0x80) |
| **Not touched by the app** | | | PA8, PB2 (BOOT1), PB10, PB11, PC4, PC6–PC12, PD2. If FPGA status/reset lines go to the MCU they are here, but the app never reads them | code (complete `gpio_init` list) |

Notes
- No EXMC NBL0/NBL1 (PE0/PE1 are key rows) and no NWAIT (PD6 is a DMM line). The FPGA bus therefore supports
  16-bit accesses only (inferred).
- One EXMC access ≈ 5 + 10 HCLK + 2 turnaround ≈ 125–140 ns, so about 7 M accesses/s. A framebuffer flush
  (19 200 halfword writes to reg 1) takes about 2.7 ms (inferred).
- The LCD, its backlight, the buzzer and the DMM board power are **not** on MCU pins. They are FPGA registers 0xFC,
  0xAD, 0xAB and 0xAA.

---

## 4. Peripheral details

### 4.1 EXMC → FPGA
`FUN_08037670` fills `exmc_norsram_parameter_struct`: region 0, write_mode async, extended mode off, async wait off,
NWAIT off, memory_write on, wrap off, burst off, databus 16-bit, memory type SRAM, no address/data mux. One timing
set for read and write: access mode A (ignored, extended mode off), address setup 5, address hold 2, data setup 10,
bus latency 2. Then `FUN_080376CE(0)` sets NRBKEN. (code)

### 4.2 SPI0: GD25Q64 drive `1:/`
- Commands, all polled with CS on PA4: 0x03 read (`FUN_08041A28`), 0x02 page program (`FUN_08041BA8`),
  0x20 4 KB sector erase (`FUN_08041C50`), 0x05 status poll (`FUN_08041CC8`), 0x06 write enable (`FUN_08041CFC`),
  0x9F JEDEC ID (`FUN_08041C00`, run by disk_initialize `FUN_0803105C`). (code)
- FatFs `1:` is mounted by `FUN_08015500`; it formats the drive if the mount returns 13 (no FS). The MSC LUN reports
  2048 × 4096-byte blocks = 8 MB (RAM 0x2000071C) with SCSI inquiry "GD32 Nand Flash 1.00" (RAM 0x200006FC). (code/data)

### 4.3 SPI1: FPGA config flash
- `FUN_080394DC` sets PB12–PB15 to floating inputs at boot, so the FPGA owns the bus while it configures (inferred).
- The app enables SPI1 only in `FUN_080388BC` (load defaults). That runs on first boot, with invalid settings, with
  the boot key combination in §5.4, from System page 2 soft key 2 (confirmed by a second press, `menu5_sub0_key`),
  and from a `practise.c` timer path (`FUN_08020134`). It then runs `FUN_0802FEA4`. That function computes a CRC32 over 0x1C200
  bytes of internal flash plus 0x96 × 0x2800 = **1 536 000 bytes of SPI1 flash** (read 0x03 only, `FUN_08041984`).
  The result is shown as "Checksum" and saved. The pins stay in SPI mode until the next reset. (code)
- The bootloader erases (0xC7) and programs (0x02) this flash during a `.upp` upgrade (boot 0x08004D88/0x08004DB4;
  see bootloader.md). (code)

### 4.4 USART0: serial SCPI console (PA9/PA10)
- The RX ISR collects up to 35 characters into 0x20000C32. CR, LF, ';' or any control character ends the line, which
  goes to the command queue via `FUN_08015438(line, 0)`. That is the same 10 × 44-byte queue (0x20000834) that USB
  fills through `FUN_0801D644(..., 1)`. (code)
- `FUN_0801C4AC` (main loop) executes queued commands. Replies go to the source: USART0 via
  `FUN_08021F7E` → `FUN_08021F08` (LF expanded to CR LF), USB via `FUN_08030420` (`FUN_0801E6A4`). (code)
- So the full SCPI command set should work over a 3.3 V UART at 115200 8N1, with no USB driver needed. The pads are
  not located (open question).

### 4.5 ADC0
`FUN_08028174`: ADC clock, PC3 and PC5 analog, scan on, inserted trigger = software (ETSIC 0x7000), right-aligned,
free mode, inserted length 2, rank 0 ← ch 15, rank 1 ← ch 13, 71.5-cycle sampling, inserted external trigger
enabled, ADC on, about 1 ms delay, calibration, first software trigger. Each read does trigger → poll EOIC → clear →
read IDATA0 (PC5, `FUN_080401A8`) or IDATA1 (PC3, `FUN_08040374`). (code)

### 4.6 USB device
| Item | SCPI identity (`DAT_20001DC5` = 1, default) | Mass storage (`DAT_20001DC5` = 0) |
|---|---|---|
| Init function | `FUN_08021DF4` | `FUN_08021E8C` |
| Driver struct (RAM, initialised data) | 0x20000650 | 0x20000568 |
| Device descriptor (flash) | 0x08064D9C: USB 2.0, EP0 64 B, **VID 5345 PID 1234**, bcdDevice 1.00, strings 1/2/3 | 0x08064D20: **VID 28E9 (GigaDevice) PID 0285** |
| Configuration descriptor (RAM) | 0x20000624, 41 B: bus-powered, 100 mA; interface class **0x05**, 2 EPs; an HID class descriptor (report descriptor 95 B at 0x08064DC4, report IDs 0x11–0x16) left over from the HID template; **EP 0x81 bulk IN 64, EP 0x01 bulk OUT 64** | 0x20000546, 32 B: self-powered, 100 mA; class 08/06/50 (MSC SCSI BOT); **EP 0x81 bulk IN 64, EP 0x02 bulk OUT 64** |
| String table | 0x08064DB4 (all strings "oscilloscope") | 0x08064D38 (same) |
| Class callbacks | init 0x0803027C, deinit 0x08030260, request 0x080302FC, data 0x080301E4 | init 0x0803DD98, deinit 0x0803DD64, request 0x0803DDD8, data 0x0803DD10 |

- The interface is class 0x05, not HID (0x03), so no OS driver binds automatically. That is why WinUSB/libusb is
  needed (inferred).
- Packet memory (0x40006000): EP0 TX 0x30 and RX 0x70 (64 B each, `FUN_08043DD8` on bus reset). Class endpoints are
  allocated in order from 0xB0 (`FUN_080435B8`). (code)
- Init sequence: PB1 high (detach), 10 ms, GPIOB/PMU/USB clocks, USB clock /2.5, PB1 to push-pull output, core reset
  (`FUN_08043310`), NVIC group 0x600, IRQ 20 at priority 1/0, PB1 low (attach). (code)
- The two identities switch with the System page 2/2 soft key 1 (`menu5_sub0_key`), a 3.5 s hold of key 9
  (forces MSC, `FUN_08037594`), or leaving the generator-mode factory menu (forces MSC, `FUN_0802EB58`).
  No SCPI node for it was found. (code)
- **Host-presence detection** has no VBUS pin. Every USB interrupt (SOF at 1 kHz) sets `DAT_200003DC` = 1 and
  stores a random number in `DAT_200003DD`. If that number stops changing between battery-task passes it counts
  down; at 0 the USB-connected icon is cleared. (code `FUN_08043ED0`, `FUN_080401D8`, icon `FUN_080470E0`)

### 4.7 FWDGT
Started by the bootloader. The app reloads it in the main loop (`main` 0x0803D498) and inside long operations:
`FUN_0800E3BC`, `FUN_08010C30`, `FUN_08010F00`, `FUN_080112BC`, `cb_0802021C`, `FUN_080282B8` (self-cal),
`FUN_0802DC20` (autoset), `FUN_0802F7CC`, `FUN_0803C3E4`. The app never touches DBG_CTL0. (code)

### 4.8 FMC and option bytes — warning
`:SECurity` is a factory command of the stock firmware that rewrites the chip's protection settings. It can lock the debug port, and a later change of those settings erases the whole flash, bootloader included.
- **Never send `:SECurity` to a scope with the stock firmware.** The patch replaces the node by `:DECode`.

The legacy keyword `SOFTWARERESET` (table 0x08047618, index 12) calls `NVIC_SystemReset` (`FUN_08041958`) from
`FUN_0801E424`. The system reset releases PA1, so the scope switches off. (code + NOTES.md)

---

## 5. Key input

### 5.1 Hardware and scan (code `FUN_080304E4`, `FUN_0803D61C`, `FUN_0803CA6C`)
- 4 × 4 matrix plus 2 direct keys plus the power key on PA0. 18 matrix/direct keys + power = **19 buttons**.
  No ADC ladder and no FPGA involvement.
- The SysTick ISR runs one scan phase on ticks 0, 1, 2, 3 of every 20 ms, so a full scan takes 4 ms and repeats
  every **20 ms**:
  - **Phase 0**: rows (PC14, PC13, PE1, PE0) = pull-up inputs; columns (PC0, PC1, PC2, PC15) = open-drain released
    (high).
  - **Phase 1**: read PC14 → bit 8 and PC13 → bit 9. If either is low, a direct key is pressed and the matrix read
    is skipped. Otherwise drive the columns low.
  - **Phase 2**: read rows into bits 0–3 (PC14, PC13, PE1, PE0), then swap: columns become inputs and rows are
    driven low.
  - **Phase 3**: read columns into bits 4–7 (PC0, PC1, PC2, PC15), then drive the columns low.
  - Result → `DAT_200000C8`. Idle = 0x3FF; a pressed line reads 0.
- `FUN_0803A67C` looks the raw value up in the 21-entry table at RAM **0x200004C8** (initialised data). The index is
  the key code; values not in the table count as "no key". (code)

### 5.2 Key codes

Scope actions are from `scope_key_handler` 0x0803E4C4; DMM actions from `FUN_08035B7C`. Arrow "focus" =
`DAT_20000501` = last menu opened (0 Trigger, 1 Channel, 2 Measure, 3 Acquire/Hori, 9 and 10 generator).

| Code | Raw | Row × column | Scope action (code) | Probable key label (inferred) | DMM mode |
|---|---|---|---|---|---|
| 1 | 0x37B | PE1 × PC15 | soft key 1 / opens current menu if hidden | F1 | soft key 1 |
| 2 | 0x3BB | PE1 × PC2 | soft key 2 | F2 | soft key 2 |
| 3 | 0x3DB | PE1 × PC1 | soft key 3 | F3 | soft key 3 |
| 4 | 0x3EB | PE1 × PC0 | soft key 4 | F4 | soft key 4 |
| 5 | 0x377 | PE0 × PC15 | mode cycle scope → DMM → generator → scope (`FUN_0803DB70`). In factory knob mode: FPGA 0xD1 = 1 | Mode | mode |
| 6 | 0x3B7 | PE0 × PC2 | open menu 1 Channel; if already open, swap CH1/CH2 (`FUN_0802F7A4`) | CH | — |
| 7 | 0x3D7 | PE0 × PC1 | open menu 3 Acquire/Hori (toggles `DAT_20000170` when `DAT_2000016C` = 1) | Hori/Acquire | sets `DAT_200000B8` |
| 8 | 0x3E7 | PE0 × PC0 | back: one menu page up, or hide the menu | Back/Return | back |
| 9 | 0x2FF | **PC14 direct to GND** | open menu 5 System (menu 8 when the factory menu is unlocked). **Hold 3.5 s**: USB → MSC and set the upgrade flag (`FUN_08037594`) | System/Utility | same |
| 10 | 0x1FF | **PC13 direct to GND** | open menu 4 Save. **Hold 3.5 s**: screenshot to `1:/HDS2XX.bmp` (`FUN_08040780`) | Save | DMM byte 0x00, only while DMM init is pending (`DAT_20001984` = 1) |
| 11 | 0x3BE | PC14 × PC2 | `+` on the vertical axis of the focus: CH = position ↑ (popup "Vertical Position"), Hori = time base, Trigger = level | ▲ | — |
| 12 | 0x3BD | PC13 × PC2 | `−` counterpart of 11 | ▼ | — |
| 13 | 0x37E | PC14 × PC15 | `+` on the other axis: CH = V/div ("Vertical Scale"), Hori = horizontal position | ► or ◄ (orientation open) | — |
| 14 | 0x3DE | PC14 × PC1 | `−` counterpart of 13 | the other of ◄/► | — |
| 15 | 0x3EE | PC14 × PC0 | open menu 2 Measure | Measure | DMM byte 0x03 (with conditions) |
| 16 | 0x3ED | PC13 × PC0 | reload palette, hide menu, **Autoset** (`FUN_0802D510`) | Auto | DMM byte 0x06 |
| 17 | 0x37D | PC13 × PC15 | open menu 0 Trigger | Trigger | DMM byte 0x02 |
| 18 | 0x3DD | PC13 × PC1 | Run/Stop (`FUN_08040598`, FPGA 0x2D) | Run/Stop | Hold toggle + DMM byte 0x01 |
| 19 | 0x35E | PC14 × (PC15+PC1) = **13+14 together** | Hori focus: horizontal position → 0 | chord | — |
| 20 | 0x3BC | (PC14+PC13) × PC2 = **11+12 together** | CH focus: channel position → 0 | chord | — |

The generator-mode handler (`FUN_0802A5D8`) uses the same codes: 1–4 soft keys, 5 mode, 8 back, 9 System,
11–14 parameter adjust, 18 output on/off (`FUN_0802A850` + `FUN_08013DF0`).

The previous note in NOTES.md is confirmed, with two corrections: 0x0F is the **Measure** menu (menu 2) and 0x10 is
**Autoset**. Codes 19 and 20 are two-key chords, not separate keys.

### 5.3 Press handling (code `FUN_0803A67C`, `FUN_0803A5CC`, `FUN_0803CE98`, `key_task` 0x080203BC)
- **Most keys act on release.** While a key is held its code is latched in `DAT_2000050A`. Keys 1–4 and 8 highlight
  their soft key while held (`FUN_0802E830`, only if the menu is visible). The others set a key-feedback state
  (`FUN_0802E2D8(2)`, meaning not traced). The code is delivered when the scan returns to idle.
- **Arrows 11–14 are delivered on every main-loop pass while held.** The handler asks `FUN_0803A5CC` how many steps
  to apply. `DAT_20000084` counts held milliseconds in SysTick.
  - Step pattern: 1 step at once, nothing until 600 ms, then 1 step per 100 ms, 3 per 100 ms after 0.9 s, 5 per
    100 ms after 1.3 s.
  - Repeat and acceleration only run when the target allows it (`DAT_20000490` = 1; V/div sets 0, so it never
    repeats).
  - Release calls `FUN_0803A5CC(1)` to reset.
- **Long press** (`FUN_0803CE98`): keys 9 and 10 start a 3500 ms timer (`DAT_20000504`) and fire once it runs out.
  The key is still delivered on release.
- Any delivered key reloads the backlight, menu-hide and auto-power-off timers (`FUN_0804046C`/`9C`/`D4`), whether
  physical or remote.
- **Hidden sequences** check a history of the last 10 physical keys:
  - 9 9 11 11 12 12 13 13 14 14 toggles the factory menu (8 in scope mode; 10/9 in generator mode, where leaving it
    also forces USB to MSC). (`FUN_0802EB58`)
  - 7 7 7 1 1 2 2 3 3 4 in scope mode enters "you can correct amplitude now!" mode (`DAT_20002782`); Back leaves and
    saves. (`FUN_0803D550`)
  - In the Measure menu, 3 3 4 4 3 4 3 4 starts the two-point **Zero_K drift calibration** against PC3; it also sets
    auto-off to Unlimited. Further steps: 3 3, 4, 3 3, 4; 8 8 cancels; 11 12 13 14 clears K. (`FUN_0800EC9C`)
- A `DAT_200004FC` "monkey test" from the factory menu feeds random codes every 100 ms (`FUN_0803B118`).

### 5.4 Boot key combination
`FUN_0803F250` loads factory defaults (`FUN_080388BC`) and clears the self-cal flag `DAT_20001ECB` when the raw scan
reads **0x359** at that point. 0x359 = rows PC13 + PE1 with columns PC1 + PC15, i.e. any two diagonal keys of
{1, 3, 17, 18}: **F1 + Run/Stop** or **F3 + Trigger** held during power-on. (code for 0x359; key pairing inferred
from the matrix)

### 5.5 `:PRACTISE:KEYSET n` (`scpi_KEYSET` 0x0803F5F8)
- Accepts n = 0–18 and stores it in `DAT_20000500`. `key_task` uses it instead of the scan on the next pass.
- What it bypasses: the release logic, the soft-key highlight, long-press timers and all hidden sequences. Codes 19
  and 20 (chords) and long presses cannot be injected.
- **Caveat (inferred from code, not tested):** an injected arrow starts the hold counter (`DAT_20000084` = 1). Only a
  physical arrow release resets it. Later injected arrows therefore see a "held > 1.3 s" state and give **5 steps**
  where repeat is allowed, or **0 steps** where it is not (e.g. V/div), until a physical arrow is pressed and
  released.

---

## 6. Power management

### 6.1 Power-on sequence
1. The user presses the power key (PA0). Hardware powers the board while the key is held (inferred).
2. Bootloader: PA1 becomes a push-pull output but is not driven high on a normal boot. It starts FWDGT and jumps to
   the app (bootloader.md §3).
3. App `SystemInit` (0x0801FFC4): FPU on, 120 MHz.
4. `main` (0x0803D498):
   - VTOR = 0x0800C800.
   - `FUN_080394DC` board init: SPI1 pins floated, SysTick, EXMC pins and timing, USART0 115200 and USART1 9600 with
     RX IRQs, DMM switch outputs, SPI0, mount `1:`.
   - `FUN_0803F400`: PA1 output, PA0 pull-down input, PB0 pull-up input, ADC, **PA1 = 1 (power latched)**,
     PB9 output.
5. `FUN_0801E3D0` builds the SCPI tree.
6. `FUN_0803F250`: FPGA/front-end init (FPGA 0xB8 = 1, 0xF8 = 1), then settings. It loads `1:/system/table.bin`
   unless the boot key combination is held or the settings are invalid; in that case it loads defaults and runs the
   SPI1 checksum. It also starts USB (`FUN_08021E70`) and loads all timers (`FUN_0804449C`).
7. `FUN_080196E4`: DMM board power bit (FPGA 0xAA) from settings.
8. If the saved mode is DMM: power up the DMM, wait 500 ms, send 0xEE, select config 0. Otherwise USART1 RX IRQ
   off.
9. `FUN_0802FD38` writes the FPGA palette.
10. Main loop (one pass ≈ one display frame):
    - watchdog kick
    - `FUN_08042AD0` power key + battery
    - `key_task`
    - `FUN_0801509C` DMM task (every 100 ms, DMM mode)
    - `FUN_0801858C` display (backlight / menu / auto-off timers, render, flush)
    - `FUN_08028048` acquisition
    - `FUN_0801C4AC` SCPI queue
    - `FUN_0802FBA0` factory calibration trigger
    - idle/demo logic
    - `FUN_08016048(2)` front-end settle (0xAE hold)
    - `FUN_08019E28` DMM init progress
    - `FUN_08012F80` Zero_K drift correction
    - `FUN_0803C3E4` calibration state machine

    (code)

The power key is still held when the main loop starts its first pass, and that counts as a press: beep, then the
1.65 s shutdown countdown starts. A press held past roughly 1.65 s after boot would switch the scope off again
(inferred).

### 6.2 Power-off paths (all end in PA1 = 0)
| Trigger | Sequence | Evidence |
|---|---|---|
| Power key with backlight on | on press: 50 ms beep (FPGA 0xAB), save settings to `1:/system/table.bin` (only if their CRC changed, `FUN_08047480`), start 1650 ms timer (`DAT_200003E0`). Still held at 0: `DAT_200003E6` = 1, **PA1 = 0**, popup 0x12 "Shutdown...". Release before 1.65 s cancels | code `FUN_08042AD0` |
| Power key with backlight off | only wakes the backlight (reloads `DAT_20000394`); no shutdown until released and pressed again | code `FUN_08042AD0` |
| Auto power-off | `DAT_2000039C` reaches 0: 500 ms beep, save settings, ~1.5 s busy wait, PA1 = 0 (no popup) | code `FUN_0803F464` (from `FUN_0801858C`) |
| Battery critical (ADC < table[0]) | popup 0x1B "Low Battery", 400 more battery-task passes, popup again, save, ~1.5 s, PA1 = 0 | code `FUN_080375F4` |
| System reset (`SOFTWARERESET`, watchdog, SYSRESETREQ) | GPIOs reset, PA1 floats low, off | code `FUN_08041958` + NOTES.md |

### 6.3 User timers
| Setting | Variable (index) | Table (ms) | Default (`FUN_080388BC`) | On expiry | Reloaded by |
|---|---|---|---|---|---|
| Backlight time | `DAT_20001DC1` → `DAT_20000394` | 0x080483E8: 30 000, 60 000, 120 000, 1 000 000 000 ("unlimited") | 3 = unlimited | FPGA 0xAD = 0 (backlight off) (`FUN_0802E0A8`) | any key, power key, battery level < 2 (every pass) |
| Menu time | `DAT_20001DC2` → `DAT_20000398` | 0x080483F8: 5 000, 10 000, 20 000, 30 000, 60 000 | 1 = 10 s | menu hidden (`FUN_0803DB58` → `FUN_08010628(0)`) | any key |
| Shutdown time (`:SHUTdown:TIMe 10\|30\|60\|UNLIMITED`) | `DAT_20001DC4` → `DAT_2000039C` | 0x0804840C: 600 000, 1 800 000, 3 600 000, 1 000 000 000 | 1 = 30 min | power off (§6.2) | any key (physical or KEYSET) and the System menu |
| Brightness (`:DISPlay:BRIGhtness`) | `DAT_20001DC0` × 10 % | FPGA 0xAD = b·(b/10)+60 | 5 = 50 % | — | rewritten every display pass |

Notes
- "Unlimited" is really 10⁹ ms = **11.6 days**.
- SCPI commands other than KEYSET **do not** reload the auto-off timer. A remote session without key presses is cut
  off after the shutdown time.
- `:SHUTdown:TIMe` (`FUN_0804180C`) changes only the index. The countdown already running keeps its old length until
  the next key press.

(code)

### 6.4 Battery, charging and drift sensing
- **Battery** (PC5, ADC IN15): read once per battery-task call, block-averaged over 200 samples
  (`DAT_200003EC`, `FUN_080401D8`). Converted to a level with the per-model threshold tables (raw 12-bit counts) and
  20 counts of hysteresis when rising (`FUN_08030130`):

  | Model test | Table | Level 0 … 5 thresholds (counts) |
  |---|---|---|
  | name without "_LS" | 0x080485C0 | 2963, 3041, 3141, 3231, 3321, 3401 |
  | "_LS" and name[4..5] = "10" | 0x080485DC | 2880, 2960, 3040, 3140, 3220, 3300 |
  | **"_LS", other (this unit, HDS2202S_LS)** | **0x080485F8** | **2820, 2850, 2900, 2957, 3051, 3146** |

  - Below level 0 = −1 (critical). Level < 2 shows "Low Battery" (popup 0x1B), repeats every 60 s
    (`DAT_200003E8`) and keeps the backlight on. Level −1 shuts down (§6.2). (code `FUN_080375B8`, `FUN_080375F4`)
  - Icon at x 296, y 5 (scope/generator) or y 9 (DMM), 18 × 10 px. Fill value per level 0–5 is 0, 1, 6, 9, 12, 14
    (from `FUN_080401D8`), drawn by `FUN_0803283C` via `FUN_080449DC`. (code)
  - Volts are not computed anywhere. With VDDA = 3.3 V the thresholds are 2.27–2.54 V at the pin. That fits a
    divider of about ×1.5 on a 1-cell Li-ion (≈3.41–3.80 V) (inferred, unverified).
- **Charging** (PB0 low): level forced to 0, low-battery logic skipped, charging flag passed to the icon.
  (code `FUN_080401D8`)
- **Drift sensor** (PC3, ADC IN13): averaged over 50 samples (`FUN_08016544(…,1)` from `FUN_08012F80` every pass).
  Per-channel offset correction = K·(ADC − ADC_cal)/1000, clamped to ±100. The FPGA offset is re-applied
  (`FUN_08023574`) when the correction moves by more than 1. K comes from the Zero_K procedure (§5.3); the debug
  string is "Zero_K ch1=%d ch2=%d" in `FUN_0801BBE0`. Active on LS hardware. (code; that the sensor is a
  temperature sensor is inferred)

### 6.5 SysTick software timers (`FUN_080304E4`, all decremented every 1 ms unless noted)
| Variable | Use |
|---|---|
| `DAT_20000080` | `delay_ms` (`FUN_080304D0`) |
| `DAT_20000084` | arrow hold time (counts **up** while non-zero) |
| `DAT_2000008C` | popup lifetime (1 s / 3 s / "forever" 10⁷) |
| `DAT_20000090` | idle/demo timer |
| `DAT_20000094` | 400 ms front-end settle (FPGA 0xAE hold) |
| `DAT_200000A8` | DMM refresh 100 ms |
| `DAT_20000394` / `398` / `39C` | backlight / menu / auto-off (§6.3) |
| `DAT_200003A0` | 300 s: DMM init is reused if you re-enter DMM within 5 min |
| `DAT_200003A4` | 300 s: LS self-calibration at most once per 5 min when returning to scope mode |
| `DAT_200003E0` | 1650 ms power-key hold |
| `DAT_200003E8` | 60 s low-battery popup repeat |
| `DAT_20000504` | 3500 ms long press (keys 9/10) |
| `DAT_20000088` | 1 s timer, set by `FUN_08039238` |
| `DAT_200003A8` | free-running ms counter (key-scan phase) |

---

## 7. DMM board control (U56 over USART1, plus GPIO and FPGA 0xAA)

`FUN_0801425C(n)` sets the front end:
- n = 0–7 sets the six GPIO lines and FPGA 0xAA bit 1 (bit 0 = DMM board power). (code)
- n = 8–14 sends USART1 byte n−8 (0x00–0x06). (code)

| Config n | Function | PB7 | PB6 | PD6 | PB5 | PB8 | PD3 | FPGA 0xAA | Meaning (inferred from callers) |
|---|---|---|---|---|---|---|---|---|---|
| 0 | `FUN_08014368` | H | H | L | L | H | L | 1 | voltage, V range (SCPI RANGe V) |
| 1 | `FUN_080141F4` | H | H | H | L | L | L | 3 | voltage, mV range (`DAT_20001DC8` = 1) |
| 2 | `FUN_08014158` | H | L | H | L | H | L | 1 | current, A range |
| 3 | `FUN_080141C0` | H | L | L | L | H | H | 1 | current, mA range (`DAT_20001DC9` = 2) |
| 4 | `FUN_08014334` | L | H | H | L | H | H | 1 | other (unidentified) |
| 5 | `FUN_08014228` | L | H | L | L | H | L | 3 | default after DMM power-cycle; R/Diode/CAP path |
| 6 | `FUN_0801418C` | L | L | L | H | H | L | 3 | R/CONT family (menu 7 key 4 when function 3) |
| 7 | `FUN_08014300` | L | L | H | H | H | L | 3 | other (unidentified) |

USART1 protocol (code `USART1_IRQHandler` 0x08021D08, `FUN_08019EA4`, `FUN_0801501C`, `FUN_08019E28`):
- **Start-up**: FPGA 0xAA bit 0 = 1, 500 ms, send 0xEE. A power-cycle variant does bit 0 off for 500 ms, on for
  500 ms, config 5, then sends 0xCC.
- **Status bytes from U56**: 0xBB = ready (ends the progress bar); 0xEE = error (popup 0x0C).
- **Readings**: ASCII lines starting "f " and ending CR LF, stored in a 6-slot × 14-byte ring at 0x20001988 and
  parsed by `FUN_08019784`.

---

## 8. Open questions (cannot be settled statically)
1. Physical labels and orientation: which of codes 13/14 is ◄ and which ►. Also confirm the labels guessed for 6, 7,
   15, 16 and 17. A KEYSET walk with photos would settle it.
2. Battery divider ratio and VDDA. These turn the thresholds into volts; measure PC5 against the battery once.
3. What sits on PC3 (NTC? where on the board).
4. Whether PB9 drives the Run/Stop key LED, and its colour logic.
5. Which relay or analog switch each DMM line (PB5–PB8, PD3, PD6) drives, and the full config → function map
   (configs 4 and 7, and the meaning of USART1 command bytes 0x00–0x06).
6. Where the USART0 pads (PA9/PA10) are on the board. They would give a serial SCPI link at 115200 8N1.
7. Whether any untouched pins (PA8, PB10, PB11, PC4, PC6–PC12, PD2) connect to FPGA status, reset or DONE lines.
   The app never uses them.
8. The real FWDGT timeout. It depends on the IRC40K frequency (12.8–25.6 s range).
9. The KEYSET arrow caveat (§5.5) is a code prediction. Check it with a remote V/div step sequence.
10. Whether holding the power key through the whole boot really switches the scope off again (§6.1).
