package io.github.gyoonus.jadx.deoptfuscator;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** Where the plugin looks for pip's Scripts folders on Windows. */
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
}
