package io.github.gyoonus.jadx.deoptfuscator;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** How the plugin finds the command's folders on Windows, tested on any system. */
class PythonScriptDirsTest {
	@TempDir
	Path tmp;

	@Test
	void listsScriptsFoldersNewestFirst() throws IOException {
		for (String name : new String[] { "Python39", "Python313", "Python312-32", "Python311" }) {
			Files.createDirectories(tmp.resolve(name).resolve("Scripts"));
		}
		Files.createDirectories(tmp.resolve("Python310")); // no Scripts folder
		Files.createDirectories(tmp.resolve("Launcher").resolve("Scripts"));
		assertEquals(List.of(tmp.resolve("Python313/Scripts"), tmp.resolve("Python312-32/Scripts"),
				tmp.resolve("Python311/Scripts"), tmp.resolve("Python39/Scripts")),
				Deobfuscator.pythonScriptDirs(tmp));
	}

	@Test
	void missingBaseFolder() {
		assertEquals(List.of(), Deobfuscator.pythonScriptDirs(tmp.resolve("missing")));
	}

	@Test
	void findsThePathVariableWhateverItsCase() {
		Map<String, String> env = new HashMap<>();
		env.put("Path", "C:\\Windows");
		env.put("PATHEXT", ".EXE");
		assertEquals("Path", Deobfuscator.pathKey(env));
		assertEquals("PATH", Deobfuscator.pathKey(new HashMap<>()));
	}
}
