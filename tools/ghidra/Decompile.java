// Print the decompiled C of the functions at the given exe offsets (script args, e.g. 0x3D2EB0), into decompiled.txt
// next to this script. Headless: analyzeHeadless <proj> KH2FM -process -noanalysis -readOnly -postScript Decompile.java 0x3D2EB0
// @category KH2
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;
import java.io.File;
import java.io.PrintWriter;

public class Decompile extends GhidraScript {
    @Override
    public void run() throws Exception {
        DecompInterface d = new DecompInterface();
        d.openProgram(currentProgram);
        File out = new File(getSourceFile().getParentFile().getFile(false), "decompiled.txt");
        try (PrintWriter w = new PrintWriter(out, "UTF-8")) {
            for (String arg : getScriptArgs()) {
                Function f = getFunctionContaining(currentProgram.getImageBase().add(Long.decode(arg)));
                if (f == null) { w.println("// " + arg + ": no function"); continue; }
                DecompileResults r = d.decompileFunction(f, 60, monitor);
                w.println("// ---- exe+" + Long.toHexString(f.getEntryPoint().subtract(currentProgram.getImageBase()))
                          + " " + f.getName());
                w.println(r.decompileCompleted() ? r.getDecompiledFunction().getC() : "// failed: " + r.getErrorMessage());
            }
        }
        println("decompiled -> " + out);
    }
}
