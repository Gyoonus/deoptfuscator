package io.github.gyoonus.jadx.deoptfuscator;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.DirectoryStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.TimeUnit;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;

/**
 * Runs {@code deoptfuscator APK -o OUT --no-sign --json} and keeps the results
 * in the plugin's cache directory, one directory per APK content and
 * deoptfuscator version.
 */
final class Deobfuscator {
	private static final Logger LOG = LoggerFactory.getLogger(Deobfuscator.class);

	static final String COMMAND = "deoptfuscator";
	private static final String RESULT = "result.json";
	private static final int DEFAULT_TIMEOUT = 600;

	private final Path cacheDir;
	private final String pathOption;
	private final int timeout;

	private boolean commandSearched;
	private Path command;
	private String version;

	Deobfuscator(Path cacheDir, String pathOption, int timeout) {
		this.cacheDir = cacheDir.toAbsolutePath().normalize();
		this.pathOption = pathOption == null ? "" : pathOption.trim();
		this.timeout = timeout > 0 ? timeout : DEFAULT_TIMEOUT;
	}

	/**
	 * Returns {@code inputs} itself if no file was replaced, otherwise a new list
	 * with each deobfuscated APK in place of its input.
	 */
	List<File> replaceInputs(List<File> inputs) {
		List<File> result = new ArrayList<>(inputs.size());
		boolean changed = false;
		for (File input : inputs) {
			File replacement = isCandidate(input) ? deobfuscate(input) : null;
			if (replacement != null) {
				result.add(replacement);
				changed = true;
			} else {
				result.add(input);
			}
		}
		return changed ? result : inputs;
	}

	private boolean isCandidate(File file) {
		if (!file.isFile() || !file.getName().toLowerCase(Locale.ROOT).endsWith(".apk")) {
			return false;
		}
		// Already a deobfuscated copy: jadx initializes plugins again when it reloads.
		return !file.toPath().toAbsolutePath().normalize().startsWith(cacheDir);
	}

	private File deobfuscate(File apk) {
		try {
			Path cmd = command();
			if (cmd == null) {
				return null;
			}
			String ver = version(cmd);
			if (ver == null) {
				return null;
			}
			Path dir = cacheDir.resolve(sha256(apk.toPath()) + '-' + ver.replaceAll("[^A-Za-z0-9._-]", "_"));
			Path output = dir.resolve(apk.getName());
			Path resultFile = dir.resolve(RESULT);
			JsonObject result = null;
			if (Files.isRegularFile(resultFile)) {
				result = JsonParser.parseString(read(resultFile)).getAsJsonObject();
				if (result.get("counter_fields_removed").getAsInt() > 0 && !Files.isRegularFile(output)) {
					result = null; // the copy was deleted: make it again
				}
			}
			if (result == null) {
				Files.createDirectories(dir);
				result = run(cmd, apk.toPath(), dir, output);
				if (result == null) {
					return null;
				}
				Files.write(resultFile, result.toString().getBytes(StandardCharsets.UTF_8));
			}
			int removed = result.get("counter_fields_removed").getAsInt();
			if (removed == 0) {
				LOG.info("Deoptfuscator: {}: no counter field removed, loading the original", apk.getName());
				return null;
			}
			LOG.info("Deoptfuscator: {}: {} counter fields removed, {} opaque predicates resolved,"
					+ " {} candidates kept; loading the deobfuscated copy {}",
					apk.getName(), removed, result.get("opaque_predicates_resolved").getAsInt(),
					result.get("candidates_kept").getAsInt(), output);
			return output.toFile();
		} catch (IOException | RuntimeException e) {
			LOG.warn("Deoptfuscator: {}: failed, loading the original", apk.getName(), e);
			return null;
		} catch (InterruptedException e) {
			Thread.currentThread().interrupt();
			LOG.warn("Deoptfuscator: {}: interrupted, loading the original", apk.getName());
			return null;
		}
	}

	/** Runs deoptfuscator; returns the pass's counts, or null if it failed. */
	private JsonObject run(Path cmd, Path apk, Path dir, Path output)
			throws IOException, InterruptedException {
		Path partial = Files.createTempFile(dir, "partial-", ".apk");
		Path stdout = dir.resolve("stdout.json");
		Path stderr = dir.resolve("stderr.log");
		LOG.info("Deoptfuscator: running {} on {}", cmd, apk.getFileName());
		try {
			Integer exit = exec(Arrays.asList(cmd.toString(), apk.toString(), "-o", partial.toString(),
					"--no-sign", "--json"), cmd, stdout, stderr);
			if (exit == null) {
				LOG.warn("Deoptfuscator: {}: no result after {} s (option {}.timeout), loading the original",
						apk.getFileName(), timeout, DeoptfuscatorPlugin.PLUGIN_ID);
				return null;
			}
			JsonObject json = lastJsonLine(read(stdout));
			if (exit != 0 || json == null || !json.has("summary") || !json.get("summary").isJsonObject()) {
				String error = json != null && json.has("error") ? json.get("error").getAsString() : lastLine(read(stderr));
				LOG.warn("Deoptfuscator: {}: deoptfuscator failed (exit status {}): {}; loading the original."
						+ " Its output is in {}", apk.getFileName(), exit, error, dir);
				return null;
			}
			JsonObject summary = json.getAsJsonObject("summary");
			JsonObject result = new JsonObject();
			for (String key : new String[] { "counter_fields_removed", "opaque_predicates_resolved", "candidates_kept" }) {
				JsonElement value = summary.get(key);
				result.addProperty(key, value == null || value.isJsonNull() ? 0 : value.getAsInt());
			}
			if (result.get("counter_fields_removed").getAsInt() > 0) {
				Files.move(partial, output, StandardCopyOption.REPLACE_EXISTING);
			}
			return result;
		} finally {
			Files.deleteIfExists(partial);
		}
	}

	Path cacheDir() {
		return cacheDir;
	}

	/**
	 * Runs {@code deoptfuscator ARGS} (a command that prints its result as one
	 * JSON object) and returns that object; throws an IOException with the
	 * command's error if it failed.
	 */
	JsonObject runJson(List<String> args) throws IOException, InterruptedException {
		Path cmd = command();
		if (cmd == null) {
			throw new IOException("the deoptfuscator command was not found; install it or set option "
					+ DeoptfuscatorPlugin.PLUGIN_ID + ".path");
		}
		Path out = Files.createTempFile("deoptfuscator-", ".json");
		Path err = Files.createTempFile("deoptfuscator-", ".log");
		try {
			List<String> argv = new ArrayList<>();
			argv.add(cmd.toString());
			argv.addAll(args);
			Integer exit = exec(argv, cmd, out, err);
			if (exit == null) {
				throw new IOException("no result after " + timeout + " s (option "
						+ DeoptfuscatorPlugin.PLUGIN_ID + ".timeout)");
			}
			JsonObject json = lastJsonLine(read(out));
			if (json != null && json.has("error")) {
				throw new IOException(json.get("error").getAsString());
			}
			if (exit != 0 || json == null) {
				throw new IOException("deoptfuscator failed (exit status " + exit + "): " + lastLine(read(err)));
			}
			return json;
		} finally {
			Files.deleteIfExists(out);
			Files.deleteIfExists(err);
		}
	}

	private String version(Path cmd) throws IOException, InterruptedException {
		if (version == null) {
			Path out = Files.createTempFile("deoptfuscator-version", ".txt");
			try {
				Integer exit = exec(Arrays.asList(cmd.toString(), "--version"), cmd, out, out);
				String text = read(out).trim();
				if (exit == null || exit != 0 || text.isEmpty()) {
					LOG.warn("Deoptfuscator: '{} --version' failed: {}", cmd, lastLine(text));
					return null;
				}
				version = lastLine(text);
			} finally {
				Files.deleteIfExists(out);
			}
		}
		return version;
	}

	/** Exit status, or null if the command did not finish in time. */
	private Integer exec(List<String> args, Path cmd, Path stdout, Path stderr)
			throws IOException, InterruptedException {
		ProcessBuilder pb = new ProcessBuilder(args);
		pb.redirectInput(ProcessBuilder.Redirect.from(new File(isWindows() ? "NUL" : "/dev/null")));
		if (stdout.equals(stderr)) {
			pb.redirectErrorStream(true);
		} else {
			pb.redirectError(stderr.toFile());
		}
		pb.redirectOutput(stdout.toFile());
		Map<String, String> env = pb.environment();
		// A GUI app started from the macOS Finder gets a short PATH; deoptfuscator
		// looks for redex-all on PATH.
		Set<String> path = new LinkedHashSet<>();
		Path parent = cmd.getParent();
		if (parent != null) {
			path.add(parent.toString());
		}
		for (Path dir : extraDirs()) {
			path.add(dir.toString());
		}
		String key = pathKey(env);
		String current = env.get(key);
		if (current != null) {
			path.addAll(Arrays.asList(current.split(File.pathSeparator)));
		}
		env.put(key, String.join(File.pathSeparator, path));
		Process process = pb.start();
		if (!process.waitFor(timeout, TimeUnit.SECONDS)) {
			process.destroyForcibly();
			return null;
		}
		return process.exitValue();
	}

	private Path command() {
		if (commandSearched) {
			return command;
		}
		commandSearched = true;
		if (!pathOption.isEmpty()) {
			Path p = Paths.get(pathOption);
			if (Files.isRegularFile(p) && Files.isExecutable(p)) {
				command = p;
			} else {
				LOG.warn("Deoptfuscator: option {}.path is '{}', which is not an executable file",
						DeoptfuscatorPlugin.PLUGIN_ID, pathOption);
			}
			return command;
		}
		List<Path> dirs = new ArrayList<>();
		String envPath = System.getenv("PATH");
		if (envPath != null) {
			for (String d : envPath.split(File.pathSeparator)) {
				if (!d.isEmpty()) {
					dirs.add(Paths.get(d));
				}
			}
		}
		dirs.addAll(extraDirs());
		List<String> names = isWindows()
				? Arrays.asList(COMMAND + ".exe", COMMAND + ".cmd", COMMAND + ".bat")
				: List.of(COMMAND);
		for (Path dir : dirs) {
			for (String name : names) {
				Path p = dir.resolve(name);
				if (Files.isRegularFile(p) && Files.isExecutable(p)) {
					command = p;
					return command;
				}
			}
		}
		LOG.warn("Deoptfuscator: the deoptfuscator command was not found on PATH or in {}; install it"
				+ " (brew install gyoonus/tap/deoptfuscator, or pip install deoptfuscator with redex-all)"
				+ " or set option {}.path. Loading the original files.", extraDirs(), DeoptfuscatorPlugin.PLUGIN_ID);
		return null;
	}

	/**
	 * The name of the PATH variable in {@code env}: Windows calls it Path, and
	 * ProcessBuilder's environment is case-sensitive there too.
	 */
	static String pathKey(Map<String, String> env) {
		for (String key : env.keySet()) {
			if (key.equalsIgnoreCase("PATH")) {
				return key;
			}
		}
		return "PATH";
	}

	private static List<Path> extraDirs() {
		String home = System.getProperty("user.home", "");
		List<Path> dirs = new ArrayList<>();
		if (isWindows()) {
			// pip's Scripts folders, which python.org's installer leaves off PATH
			// by default: pip install --user, then a per-user Python's own.
			String appData = System.getenv("APPDATA");
			if (appData != null && !appData.isEmpty()) {
				dirs.addAll(pythonScriptDirs(Paths.get(appData, "Python")));
			}
			String localAppData = System.getenv("LOCALAPPDATA");
			if (localAppData != null && !localAppData.isEmpty()) {
				dirs.addAll(pythonScriptDirs(Paths.get(localAppData, "Programs", "Python")));
			}
		} else {
			dirs.add(Paths.get("/opt/homebrew/bin"));
			dirs.add(Paths.get("/usr/local/bin"));
		}
		if (!home.isEmpty()) {
			// uv tool install and pipx, on every system.
			dirs.add(Paths.get(home, ".local", "bin"));
		}
		return dirs;
	}

	/** The Scripts folder of each Python3... folder in {@code base}, newest Python first. */
	static List<Path> pythonScriptDirs(Path base) {
		List<Path> dirs = new ArrayList<>();
		if (!Files.isDirectory(base)) {
			return dirs;
		}
		try (DirectoryStream<Path> stream = Files.newDirectoryStream(base, "Python3*")) {
			for (Path dir : stream) {
				Path scripts = dir.resolve("Scripts");
				if (Files.isDirectory(scripts)) {
					dirs.add(scripts);
				}
			}
		} catch (IOException e) {
			return dirs;
		}
		dirs.sort(Comparator.comparingInt((Path p) -> pythonVersion(p.getParent().getFileName().toString()))
				.reversed());
		return dirs;
	}

	/** 312 for Python312 or Python312-32; -1 if the name has no number. */
	private static int pythonVersion(String name) {
		String digits = name.substring("Python".length()).replaceAll("[^0-9].*$", "");
		return digits.isEmpty() ? -1 : Integer.parseInt(digits);
	}

	private static boolean isWindows() {
		return System.getProperty("os.name", "").toLowerCase(Locale.ROOT).startsWith("windows");
	}

	private static JsonObject lastJsonLine(String text) {
		String[] lines = text.split("\\R");
		for (int i = lines.length - 1; i >= 0; i--) {
			String line = lines[i].trim();
			if (line.startsWith("{")) {
				try {
					return JsonParser.parseString(line).getAsJsonObject();
				} catch (JsonParseException | IllegalStateException e) {
					return null;
				}
			}
		}
		return null;
	}

	private static String lastLine(String text) {
		String[] lines = text.trim().split("\\R");
		return lines[lines.length - 1];
	}

	private static String read(Path file) throws IOException {
		return Files.exists(file) ? new String(Files.readAllBytes(file), StandardCharsets.UTF_8) : "";
	}

	private static String sha256(Path file) throws IOException {
		MessageDigest md;
		try {
			md = MessageDigest.getInstance("SHA-256");
		} catch (NoSuchAlgorithmException e) {
			throw new IllegalStateException(e);
		}
		byte[] buf = new byte[1 << 16];
		try (InputStream in = Files.newInputStream(file)) {
			int n;
			while ((n = in.read(buf)) > 0) {
				md.update(buf, 0, n);
			}
		}
		StringBuilder sb = new StringBuilder();
		for (byte b : md.digest()) {
			sb.append(String.format("%02x", b));
		}
		return sb.toString();
	}
}
