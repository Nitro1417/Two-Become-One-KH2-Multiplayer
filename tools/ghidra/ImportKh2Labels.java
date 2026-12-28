// Name the addresses the KH2 co-op mod knows: labels.txt next to this script (made by make_labels.py), or the file
// given as the script's argument (e.g. tcm_labels.txt from make_tcm_labels.py). A function where Ghidra found one
// starting there, else a label; the comment goes in the plate comment. Names we gave already stay: another source's
// name is added beside them as a second label and its comment is appended.
// @category KH2
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.Symbol;
import java.io.File;
import java.nio.file.Files;

public class ImportKh2Labels extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File f = args.length > 0 ? new File(args[0])
                                 : new File(getSourceFile().getParentFile().getFile(false), "labels.txt");
        int named = 0, added = 0;
        for (String line : Files.readAllLines(f.toPath())) {
            String[] p = line.split("\t", 3);
            if (p.length < 2) continue;
            Address a = currentProgram.getImageBase().add(Long.decode(p[0]));
            Function fn = getFunctionAt(a);
            Symbol cur = getSymbolAt(a);
            boolean ours = cur != null && cur.getSource() == SourceType.USER_DEFINED && !cur.getName().equals(p[1])
                    && !(p[1].startsWith("tcm_") && cur.getName().startsWith("tcm_"));
            if (ours && !p[1].startsWith("tcm_") && cur.getName().startsWith("tcm_")) ours = false; // ours over theirs
            if (fn != null && !ours) { fn.setName(p[1], SourceType.USER_DEFINED); named++; }
            else { createLabel(a, p[1], fn == null && !ours, SourceType.USER_DEFINED); added++; }
            if (p.length > 2) {
                String c = getPlateComment(a);
                String add = p[2].startsWith("TCM-Murray") ? p[2] : "kh2coop: " + p[2];
                if (c == null || c.isEmpty()) setPlateComment(a, add);
                else if (!c.contains(add)) setPlateComment(a, c + "\n" + add);
            }
        }
        println("KH2 labels from " + f.getName() + ": " + named + " named, " + added + " added beside");
    }
}
