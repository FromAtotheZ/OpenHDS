// Pre-analysis setup for the OWON HDS2202S MCU app (GD32F30x, linked at 0x0800C800).
// Creates the memory map, peripheral register labels, vector-table functions and
// any known symbols. Script args: one or more TSV files (see tools/svd2labels.py)
// with lines  PERIPH|REG|IRQ|FUNC|LABEL <tab> addr <tab> size <tab> name
//@category OWON

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.data.*;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.symbol.SourceType;

import java.nio.file.*;
import java.util.*;

public class OwonSetup extends GhidraScript {

    static final long APP_BASE = 0x0800C800L;
    static final int VECTORS = 76; // 16 core + 60 IRQ slots
    static final String[] CORE = {"__initial_sp", "Reset_Handler", "NMI_Handler", "HardFault_Handler",
        "MemManage_Handler", "BusFault_Handler", "UsageFault_Handler", null, null, null, null,
        "SVC_Handler", "DebugMon_Handler", null, "PendSV_Handler", "SysTick_Handler"};

    Address a(long off) { return toAddr(off); }

    long num(String s) { return Long.decode(s.trim()); }

    void block(String name, long start, long len, boolean w, boolean x, boolean vol) throws Exception {
        Memory mem = currentProgram.getMemory();
        Address s = a(start), e = a(start + len - 1);
        if (mem.intersects(s, e)) { println("skip overlapping block " + name); return; }
        MemoryBlock b = mem.createUninitializedBlock(name, s, len, false);
        b.setRead(true); b.setWrite(w); b.setExecute(x); b.setVolatile(vol);
    }

    void label(long addr, String name) throws Exception {
        currentProgram.getSymbolTable().createLabel(a(addr), name, SourceType.IMPORTED);
    }

    void func(long addr, String name) throws Exception {
        Address ad = a(addr & ~1L);
        Function f = getFunctionAt(ad);
        if (f == null) {
            disassemble(ad);
            f = createFunction(ad, name);
        } else if (name != null && f.getName().startsWith("FUN_")) {
            f.setName(name, SourceType.IMPORTED);
        }
        if (f == null && name != null) label(addr & ~1L, name);
    }

    @Override
    public void run() throws Exception {
        // The raw import is RWX; flash must be read-only or the decompiler won't trust
        // literal-pool constants (globals show up as *DAT_xxx instead of real addresses).
        MemoryBlock app = currentProgram.getMemory().getBlocks()[0];
        app.setName("FLASH_APP");
        app.setWrite(false);
        long appEnd = app.getEnd().getOffset() + 1;

        // Memory map (only what is actually useful; avoids bogus pointers from float constants)
        block("BOOTLOADER", 0x08000000L, APP_BASE - 0x08000000L, false, true, false);
        block("FLASH_DATA", appEnd, 0x08300000L - appEnd, false, false, false);
        block("DEVICE_INFO", 0x1FFFF7E0L, 0x20, false, false, true);
        block("OPTION_BYTES", 0x1FFFF800L, 0x10, true, false, true);
        long sramData = 0;
        for (String path : getScriptArgs()) {
            if (!path.endsWith(".bin")) continue; // initial RAM image from tools/keil_rwdata.py
            byte[] init = Files.readAllBytes(Paths.get(path));
            currentProgram.getMemory().createInitializedBlock("SRAM_DATA", a(0x20000000L),
                new java.io.ByteArrayInputStream(init), init.length, monitor, false).setWrite(true);
            sramData = init.length;
        }
        block("SRAM", 0x20000000L + sramData, 0x18000 - sramData, true, false, false);
        block("EXMC_BANK0", 0x60000000L, 0x04000000L, true, false, true);
        block("SCS", 0xE000E000L, 0x1000, true, false, true);
        block("DBG", 0xE0042000L, 0x400, true, false, true);
        label(0x1FFFF7E0L, "FLASH_SIZE_KB");
        label(0x1FFFF7E8L, "DEVICE_UID");
        label(0x1FFFF800L, "OB_SPC");

        Map<Integer, String> irqs = new HashMap<>();
        List<String[]> regs = new ArrayList<>(), funcs = new ArrayList<>(), labels = new ArrayList<>();
        for (String path : getScriptArgs()) {
            if (!path.endsWith(".tsv")) continue;
            for (String line : Files.readAllLines(Paths.get(path))) {
                String[] f = line.split("\t");
                if (f.length < 4) continue;
                switch (f[0]) {
                    case "PERIPH":
                        if (num(f[1]) < 0xE0000000L) block(f[3], num(f[1]), num(f[2]), true, false, true);
                        break;
                    case "REG": regs.add(f); break;
                    case "IRQ": irqs.put((int) num(f[1]), f[3]); break;
                    case "FUNC": funcs.add(f); break;
                    case "LABEL": labels.add(f); break;
                }
            }
        }
        for (String[] r : regs) {
            long ad = num(r[1]);
            if (getMemoryBlock(a(ad)) == null) continue;
            label(ad, r[3]);
            DataType dt = num(r[2]) == 16 ? UnsignedShortDataType.dataType : UnsignedIntegerDataType.dataType;
            try { createData(a(ad), dt); } catch (Exception ignored) { }
        }

        // Vector table (unused IRQs all share one stub; name it first so no IRQ claims it)
        func(0x0800C95FL, "Default_Handler");
        for (int i = 0; i < VECTORS; i++) {
            long slot = APP_BASE + 4L * i;
            createDWord(a(slot));
            long target = getInt(a(slot)) & 0xFFFFFFFFL;
            String name = i < 16 ? CORE[i] : irqs.getOrDefault(i - 16, "IRQ" + (i - 16)) + "_IRQHandler";
            if (name != null) label(slot, "vec_" + name);
            if (i == 0 || target == 0) continue;
            func(target, getFunctionAt(a(target & ~1L)) == null ? name : null);
        }

        for (String[] f : funcs) func(num(f[1]), f[3]);
        for (String[] l : labels) label(num(l[1]), l[3]);

        try {
            setAnalysisOption(currentProgram, "ARM Aggressive Instruction Finder", "true");
        } catch (Exception e) {
            println("could not enable aggressive instruction finder: " + e.getMessage());
        }
        println("OwonSetup done: " + regs.size() + " registers, " + irqs.size() + " IRQs");
    }
}
