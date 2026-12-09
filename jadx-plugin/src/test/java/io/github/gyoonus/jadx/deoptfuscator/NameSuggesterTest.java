package io.github.gyoonus.jadx.deoptfuscator;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.DisabledOnOs;
import org.junit.jupiter.api.condition.OS;
import org.junit.jupiter.api.io.TempDir;

import jadx.api.JadxArgs;
import jadx.api.JadxDecompiler;
import jadx.api.JavaClass;
import jadx.api.JavaField;
import jadx.api.JavaMethod;
import jadx.api.JavaNode;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * The parts of "Suggest names with Claude" that need no window: targets of
 * jadx's nodes in the 2buntu fixture, and the deoptfuscator command lines and
 * results, with a stand-in for the command (nothing is sent anywhere).
 */
class NameSuggesterTest {
	private static final String PROVIDER = "o.ˏˏ"; // the manifest's ContentProvider
	private static final String LISTENER = "o.ˋᐝ$if"; // a nested interface

	@TempDir
	Path tmp;

	private JadxDecompiler load() {
		JadxArgs args = new JadxArgs();
		args.setInputFiles(new ArrayList<>(List.of(new File(System.getProperty("deopt.fixture")))));
		args.getPluginOptions().put("deoptfuscator.enable", "no");
		JadxDecompiler jadx = new JadxDecompiler(args);
		jadx.load();
		return jadx;
	}

	private static JavaClass byRawName(JadxDecompiler jadx, String name) {
		return jadx.getClassesWithInners().stream().filter(c -> c.getRawName().equals(name)).findFirst()
				.orElse(null);
	}

	@Test
	void targetsUseTheNamesInTheFile() {
		try (JadxDecompiler jadx = load()) {
			JavaClass provider = byRawName(jadx, PROVIDER);
			assertNotNull(provider);
			assertEquals("Lo/ˏˏ;", NameSuggester.target(provider));
			JavaClass listener = byRawName(jadx, LISTENER);
			assertNotNull(listener);
			assertEquals("Lo/ˋᐝ$if;", NameSuggester.target(listener));

			JavaMethod query = provider.getMethods().stream()
					.filter(m -> m.getMethodNode().getMethodInfo().getName().equals("query"))
					.findFirst().orElseThrow();
			assertEquals("Lo/ˏˏ;->query(Landroid/net/Uri;[Ljava/lang/String;Ljava/lang/String;"
					+ "[Ljava/lang/String;Ljava/lang/String;)Landroid/database/Cursor;", NameSuggester.target(query));
			JavaField helper = provider.getFields().stream()
					.filter(f -> f.getFieldNode().getFieldInfo().getName().equals("ˏ"))
					.findFirst().orElseThrow();
			assertEquals("Lo/ˏˏ;->ˏ:Lo/ˎˎ;", NameSuggester.target(helper));

			// jadx's renames do not change the target.
			provider.getClassNode().rename("Provider");
			assertEquals("Lo/ˏˏ;", NameSuggester.target(provider));

			Map<String, JavaNode> nodes = NameSuggester.nodes(provider);
			assertSame(provider, nodes.get("Lo/ˏˏ;"));
			assertSame(query, nodes.get(NameSuggester.target(query)));
			assertSame(helper, nodes.get("Lo/ˏˏ;->ˏ:Lo/ˎˎ;"));
			assertEquals(Map.of("Lo/ˏˏ;->ˏ:Lo/ˎˎ;", helper), NameSuggester.nodes(helper));
		}
	}

	@Test
	void picksTheOnlyApk() {
		File apk = new File("a.apk");
		assertSame(apk, NameSuggester.apk(List.of(new File("x.dex"), apk)));
		assertNull(NameSuggester.apk(List.of(apk, new File("b.APK"))));
		assertNull(NameSuggester.apk(List.of()));
	}

	@Test
	void usableNames() {
		for (String name : new String[] { "ImageLoader", "displayImage", "mCache", "_x" }) {
			assertTrue(NameSuggester.usableName(name), name);
		}
		for (String name : new String[] { "", "com.x.Thing", "Outer$Inner", "new", "2fast", "a b", "_" }) {
			assertFalse(NameSuggester.usableName(name), name);
		}
	}

	/** A stand-in for deoptfuscator that records its arguments and prints {@code json}. */
	private Deobfuscator fake(String json, int exit) throws IOException {
		Path cmd = tmp.resolve("deoptfuscator");
		String text = "#!/bin/sh\n"
				+ "printf '%s\\n' \"$@\" > '" + tmp.resolve("args.txt") + "'\n"
				+ "while [ $# -gt 0 ]; do\n"
				+ "  if [ \"$1\" = --targets-file ]; then cp \"$2\" '" + tmp.resolve("targets.txt") + "'; fi\n"
				+ "  shift\n"
				+ "done\n"
				+ "echo 'progress' >&2\n"
				+ "cat <<'EOF'\n" + json + "\nEOF\n"
				+ "exit " + exit + "\n";
		Files.write(cmd, text.getBytes(StandardCharsets.UTF_8));
		assertTrue(cmd.toFile().setExecutable(true));
		return new Deobfuscator(tmp.resolve("cache"), cmd.toString(), 60);
	}

	/** The stand-in's arguments, with the path of the targets file as TARGETS. */
	private List<String> args() throws IOException {
		List<String> args = Files.readAllLines(tmp.resolve("args.txt"), StandardCharsets.UTF_8);
		int i = args.indexOf("--targets-file");
		assertTrue(i > 0, args.toString());
		args.set(i + 1, "TARGETS");
		return args;
	}

	private List<String> targets() throws IOException {
		return Files.readAllLines(tmp.resolve("targets.txt"), StandardCharsets.UTF_8);
	}

	@Test
	@DisabledOnOs(OS.WINDOWS)
	void estimates() throws Exception {
		NameSuggester s = new NameSuggester(fake("{\"requests\": 1, \"estimate\": {\"requests\": 1,"
				+ " \"identifiers\": 7, \"input_tokens\": 5400, \"output_tokens\": 670,"
				+ " \"cost_usd\": {\"sonnet\": 0.02, \"opus\": 0.04}}, \"default_model\": \"opus\","
				+ " \"prompts\": \"/x\"}", 0));
		File apk = tmp.resolve("app.apk").toFile();
		long start = System.currentTimeMillis() - 1000;
		NameSuggester.Estimate est = s.estimate(apk, "Lo/ˏˏ;", "");
		assertEquals(1, est.requests);
		assertEquals(7, est.identifiers);
		assertEquals(5400, est.inputTokens);
		assertEquals(Map.of("sonnet", 0.02, "opus", 0.04), est.costUsd);
		assertEquals("opus", est.defaultModel);
		assertEquals(List.of("opus", "sonnet"), est.models()); // the default first
		// An older command names no default: its order stays.
		NameSuggester.Estimate old = new NameSuggester.Estimate(1, 7, 5400, est.costUsd, null);
		assertEquals(List.of("sonnet", "opus"), old.models());
		assertEquals(List.of("suggest-names", apk.getPath(), "--targets-file", "TARGETS", "--cache-dir",
				tmp.resolve("cache").toAbsolutePath().normalize().toString(), "--json", "--dry-run"), args());
		assertEquals(List.of("Lo/ˏˏ;"), targets()); // not in the arguments: see NameSuggester.run
		assertFalse(Files.list(Paths.get(System.getProperty("java.io.tmpdir")))
				.anyMatch(p -> p.getFileName().toString().startsWith("deoptfuscator-target-")
						&& p.toFile().lastModified() >= start), "the targets file is deleted");
	}

	@Test
	@DisabledOnOs(OS.WINDOWS)
	void suggests() throws Exception {
		NameSuggester s = new NameSuggester(fake("{\"model\": \"claude-x\", \"suggestions\": ["
				+ "{\"id\": \"c1\", \"kind\": \"class\", \"target\": \"Lo/ˏˏ;\", \"descriptor\": \"Lo/ˏˏ;\","
				+ " \"name\": \"ArticleProvider\", \"reason\": \"a ContentProvider\", \"status\": \"suggested\"},"
				+ "{\"id\": \"f2\", \"kind\": \"field\", \"target\": \"Lo/ˏˏ;->ˏ:Lo/ˎˎ;\","
				+ " \"descriptor\": \"Lo/ˏˏ;->ˏ:Lo/ˎˎ;\", \"status\": \"no answer\"}],"
				+ " \"problems\": [{\"family\": \"Lo/ˏˏ;\", \"refusal\": \"cyber\"}]}", 0));
		File apk = tmp.resolve("app.apk").toFile();
		NameSuggester.Result r = s.suggest(apk, "Lo/ˏˏ;", "sonnet", "medium");
		assertEquals("claude-x", r.model);
		assertEquals(1, r.suggestions.size());
		NameSuggester.Suggestion first = r.suggestions.get(0);
		assertEquals("Lo/ˏˏ;", first.descriptor);
		assertEquals("ArticleProvider", first.name);
		assertEquals("a ContentProvider", first.reason);
		assertEquals(List.of("Lo/ˏˏ;: declined (cyber)"), r.problems);
		List<String> args = args();
		assertEquals(List.of("--model", "sonnet", "--effort", "medium", "--yes", "--no-write"),
				args.subList(7, args.size()));
		assertEquals(List.of("Lo/ˏˏ;"), targets());
	}

	@Test
	@DisabledOnOs(OS.WINDOWS)
	void reportsTheCommandsError() throws Exception {
		NameSuggester s = new NameSuggester(fake("{\"error\": \"no Claude API credentials\"}", 1));
		IOException e = assertThrows(IOException.class,
				() -> s.suggest(tmp.resolve("app.apk").toFile(), "Lo/ˏˏ;", "opus", "medium"));
		assertEquals("no Claude API credentials", e.getMessage());

		NameSuggester missing = new NameSuggester(new Deobfuscator(tmp.resolve("cache"),
				tmp.resolve("nothing").toString(), 60));
		e = assertThrows(IOException.class, () -> missing.estimate(tmp.resolve("app.apk").toFile(), "Lo/a;", ""));
		assertTrue(e.getMessage().contains("deoptfuscator.path"), e.getMessage());
	}

	@Test
	void fixtureExists() {
		assertTrue(Files.isRegularFile(Paths.get(System.getProperty("deopt.fixture"))));
	}
}
