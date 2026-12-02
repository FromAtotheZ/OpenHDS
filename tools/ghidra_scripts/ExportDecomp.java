// Decompile every function and write one greppable C file, plus a function index TSV.
// Script args: <out.c> [<index.tsv>]
//@category OWON

import ghidra.app.decompiler.*;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;

import java.io.PrintWriter;

public class ExportDecomp extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        DecompInterface di = new DecompInterface();
        di.setOptions(new DecompileOptions());
        di.openProgram(currentProgram);
        int ok = 0, fail = 0;
        try (PrintWriter c = new PrintWriter(args[0], "UTF-8");
             PrintWriter idx = args.length > 1 ? new PrintWriter(args[1], "UTF-8") : null) {
            if (idx != null) idx.println("address\tname\tbytes\tcallers\tcallees");
            for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
                if (monitor.isCancelled()) break;
                long size = f.getBody().getNumAddresses();
                if (idx != null) idx.printf("%s\t%s\t%d\t%d\t%d%n", f.getEntryPoint(), f.getName(), size,
                        f.getCallingFunctions(monitor).size(), f.getCalledFunctions(monitor).size());
                c.printf("%n// ==== %s @ %s (%d bytes)%n", f.getName(), f.getEntryPoint(), size);
                DecompileResults r = di.decompileFunction(f, 120, monitor);
                if (r != null && r.decompileCompleted()) {
                    c.println(r.getDecompiledFunction().getC());
                    ok++;
                } else {
                    c.println("// decompile failed: " + (r == null ? "null" : r.getErrorMessage()));
                    fail++;
                }
            }
        } finally {
            di.dispose();
        }
        println("ExportDecomp: " + ok + " functions decompiled, " + fail + " failed");
    }
}
