package io.github.gyoonus.jadx.deoptfuscator;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.DisabledOnOs;
import org.junit.jupiter.api.condition.OS;
import org.junit.jupiter.api.io.TempDir;

import jadx.api.JadxArgs;
import jadx.api.JadxDecompiler;
import jadx.core.plugins.files.IJadxFilesGetter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Drives the plugin with a stand-in for the deoptfuscator command (a shell
 * script that copies the APK and prints the JSON the real command prints), so
 * the tests need neither redex-all nor Python.
 */
@DisabledOnOs(OS.WINDOWS)
class DeoptfuscatorPluginTest {
	@TempDir
	Path tmp;

	private Path apk;
	private Path cache;
	private Path calls;

	@BeforeEach
	void setUp() throws IOException {
		apk = tmp.resolve("app.apk");
		Files.copy(Paths.get(System.getProperty("deopt.fixture")), apk);
		cache = Files.createDirectories(tmp.resolve("cache"));
		calls = tmp.resolve("calls.txt");
	}

	/** A deoptfuscator stand-in that reports {@code removed} counter fields. */
	private Path fakeCommand(int removed) throws IOException {
		String json = "{\"output\": \"$3\", \"signed\": false, \"dex_files\": 1, \"report\": null,"
				+ " \"summary\": {\"opaque_predicates_resolved\": " + (removed * 4) + ","
				+ " \"counter_fields_removed\": " + removed + ", \"candidates_kept\": 1,"
				+ " \"reads_replaced\": 0, \"writes_removed\": 0, \"kept_reasons\": {}}}";
		return script("cp \"$1\" \"$3\"\necho '[1/3] redex: 1 dex file(s)' >&2\necho '" + json.replace("$3", "'\"$3\"'") + "'\n");
	}

	private Path failingCommand() throws IOException {
		return script("echo 'error: redex-all failed' >&2\necho '{\"error\": \"redex-all failed\"}'\nexit 1\n");
	}

	private Path script(String body) throws IOException {
		Path cmd = tmp.resolve("deoptfuscator");
		String text = "#!/bin/sh\n"
				+ "if [ \"$1\" = --version ]; then echo 9.9.9; exit 0; fi\n"
				+ "echo call >> '" + calls + "'\n"
				+ body;
		Files.write(cmd, text.getBytes(StandardCharsets.UTF_8));
		assertTrue(cmd.toFile().setExecutable(true));
		return cmd;
	}

	private int callCount() throws IOException {
		return Files.exists(calls) ? Files.readAllLines(calls).size() : 0;
	}

	private List<File> replace(Path cmd, List<File> inputs) {
		return new Deobfuscator(cache, cmd.toString(), 60).replaceInputs(inputs);
	}

	@Test
	void replacesAnApkWhoseCountersWereRemoved() throws IOException {
		Path cmd = fakeCommand(3);
		List<File> inputs = List.of(apk.toFile());

		List<File> result = replace(cmd, inputs);
		assertNotEquals(inputs, result);
		File copy = result.get(0);
		assertTrue(copy.toPath().startsWith(cache), copy.toString());
		assertEquals("app.apk", copy.getName());
		assertTrue(copy.isFile());
		assertEquals(1, callCount());

		// Cached: a second jadx session does not run the command again.
		assertEquals(result, replace(cmd, inputs));
		assertEquals(1, callCount());

		// jadx initializes plugins again on reload, with the copy as input.
		assertSame(result, replace(cmd, result));
		assertEquals(1, callCount());

		// A deleted copy is made again.
		Files.delete(copy.toPath());
		assertEquals(result, replace(cmd, inputs));
		assertEquals(2, callCount());
	}

	@Test
	void keepsAnApkWithNoCounterRemoved() throws IOException {
		Path cmd = fakeCommand(0);
		List<File> inputs = List.of(apk.toFile());
		assertSame(inputs, replace(cmd, inputs));
		assertSame(inputs, replace(cmd, inputs));
		assertEquals(1, callCount(), "the result is cached");
	}

	@Test
	void keepsTheApkWhenTheCommandFails() throws IOException {
		Path cmd = failingCommand();
		List<File> inputs = List.of(apk.toFile());
		assertSame(inputs, replace(cmd, inputs));
		assertSame(inputs, replace(cmd, inputs));
		assertEquals(2, callCount(), "a failure is not cached");
	}

	@Test
	void keepsTheApkWithoutTheCommand() {
		List<File> inputs = List.of(apk.toFile());
		assertSame(inputs, replace(tmp.resolve("missing"), inputs));
	}

	@Test
	void leavesOtherFilesAlone() throws IOException {
		Path dex = Files.write(tmp.resolve("classes.dex"), new byte[] { 1 });
		List<File> inputs = List.of(dex.toFile());
		assertSame(inputs, replace(fakeCommand(3), inputs));
		assertEquals(0, callCount());
	}

	/** jadx loads the copy in place of the APK, not as well as it. */
	@Test
	void jadxLoadsTheCopyInsteadOfTheApk() throws IOException {
		Path cmd = fakeCommand(3);
		Set<String> plain;
		try (JadxDecompiler jadx = new JadxDecompiler(args(cmd, false))) {
			jadx.load();
			assertEquals(List.of(apk.toFile()), jadx.getArgs().getInputFiles());
			plain = classNames(jadx);
		}
		assertEquals(0, callCount());
		assertFalse(plain.isEmpty());

		try (JadxDecompiler jadx = new JadxDecompiler(args(cmd, true))) {
			jadx.load();
			List<File> inputs = jadx.getArgs().getInputFiles();
			assertEquals(1, inputs.size());
			assertTrue(inputs.get(0).toPath().startsWith(tmp.resolve("jadx-cache")), inputs.toString());
			assertEquals(plain, classNames(jadx));
			assertEquals(plain.size(), jadx.getClassesWithInners().size());
		}
		assertEquals(1, callCount());
	}

	private JadxArgs args(Path cmd, boolean enable) throws IOException {
		Path config = Files.createDirectories(tmp.resolve("jadx-config"));
		Path cacheDir = Files.createDirectories(tmp.resolve("jadx-cache"));
		Path tempDir = Files.createDirectories(tmp.resolve("jadx-temp"));
		JadxArgs args = new JadxArgs();
		args.setInputFiles(new ArrayList<>(List.of(apk.toFile())));
		args.setFilesGetter(new IJadxFilesGetter() {
			@Override
			public Path getConfigDir() {
				return config;
			}

			@Override
			public Path getCacheDir() {
				return cacheDir;
			}

			@Override
			public Path getTempDir() {
				return tempDir;
			}
		});
		args.getPluginOptions().put("deoptfuscator.enable", enable ? "yes" : "no");
		args.getPluginOptions().put("deoptfuscator.path", cmd.toString());
		return args;
	}

	private static Set<String> classNames(JadxDecompiler jadx) {
		Set<String> names = new java.util.TreeSet<>();
		jadx.getClassesWithInners().forEach(c -> names.add(c.getRawName()));
		return names;
	}
}
