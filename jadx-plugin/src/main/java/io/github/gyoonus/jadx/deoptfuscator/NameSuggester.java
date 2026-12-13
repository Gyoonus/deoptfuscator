package io.github.gyoonus.jadx.deoptfuscator;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import jadx.api.JavaClass;
import jadx.api.JavaField;
import jadx.api.JavaMethod;
import jadx.api.JavaNode;
import jadx.core.codegen.TypeGen;
import jadx.core.dex.info.FieldInfo;

/**
 * Asks {@code deoptfuscator suggest-names} for names of a class, method or
 * field that jadx shows. The command reads Deoptfuscator's output (the copy
 * jadx loaded, or the APK, deobfuscated first if needed) and sends the code of
 * the class family to the Claude API with the user's own credentials.
 */
final class NameSuggester {
	private final Deobfuscator deoptfuscator;

	NameSuggester(Deobfuscator deoptfuscator) {
		this.deoptfuscator = deoptfuscator;
	}

	/** What a dry run estimates. */
	static final class Estimate {
		final int requests;
		final int identifiers;
		final long inputTokens;
		/** Model line (opus, sonnet) to USD, at list prices. */
		final Map<String, Double> costUsd;
		/** The line the command asks when given none; null if it did not say. */
		final String defaultModel;

		Estimate(int requests, int identifiers, long inputTokens, Map<String, Double> costUsd,
				String defaultModel) {
			this.requests = requests;
			this.identifiers = identifiers;
			this.inputTokens = inputTokens;
			this.costUsd = costUsd;
			this.defaultModel = defaultModel;
		}

		/** The estimated lines, the default first. */
		List<String> models() {
			List<String> out = new ArrayList<>(costUsd.keySet());
			if (out.remove(defaultModel)) {
				out.add(0, defaultModel);
			}
			return out;
		}
	}

	/** One suggested name. */
	static final class Suggestion {
		final String descriptor;
		final String kind;
		final String name;
		final String reason;

		Suggestion(String descriptor, String kind, String name, String reason) {
			this.descriptor = descriptor;
			this.kind = kind;
			this.name = name;
			this.reason = reason;
		}
	}

	/** What a run returned. */
	static final class Result {
		final String model;
		final List<Suggestion> suggestions;
		final List<String> problems;

		Result(String model, List<Suggestion> suggestions, List<String> problems) {
			this.model = model;
			this.suggestions = suggestions;
			this.problems = problems;
		}
	}

	/** Estimates the cost of naming {@code target}; sends nothing. */
	Estimate estimate(File apk, String target, String model) throws IOException, InterruptedException {
		JsonObject json = run(apk, target, model, null, "--dry-run");
		JsonObject est = json.getAsJsonObject("estimate");
		Map<String, Double> cost = new LinkedHashMap<>();
		for (Map.Entry<String, JsonElement> e : est.getAsJsonObject("cost_usd").entrySet()) {
			cost.put(e.getKey(), e.getValue().getAsDouble());
		}
		JsonElement def = json.get("default_model");
		return new Estimate(est.get("requests").getAsInt(), est.get("identifiers").getAsInt(),
				est.get("input_tokens").getAsLong(), cost,
				def == null || def.isJsonNull() ? null : def.getAsString());
	}

	/** Asks Claude for names; the names file is left alone. */
	Result suggest(File apk, String target, String model, String effort) throws IOException, InterruptedException {
		// --yes: the user confirmed the estimate.
		JsonObject json = run(apk, target, model, effort, "--yes", "--no-write");
		List<Suggestion> out = new ArrayList<>();
		for (JsonElement e : json.getAsJsonArray("suggestions")) {
			JsonObject s = e.getAsJsonObject();
			if (s.has("name") && s.has("descriptor")) {
				out.add(new Suggestion(s.get("descriptor").getAsString(), s.get("kind").getAsString(),
						s.get("name").getAsString(), s.has("reason") ? s.get("reason").getAsString() : ""));
			}
		}
		List<String> problems = new ArrayList<>();
		if (json.has("problems")) {
			for (JsonElement e : json.getAsJsonArray("problems")) {
				JsonObject p = e.getAsJsonObject();
				String what = p.has("refusal") ? "declined (" + p.get("refusal").getAsString() + ")"
						: p.has("error") ? p.get("error").getAsString() : "no answer";
				problems.add(p.get("family").getAsString() + ": " + what);
			}
		}
		String used = json.has("model") && !json.get("model").isJsonNull() ? json.get("model").getAsString() : model;
		return new Result(used, out, problems);
	}

	/**
	 * Runs suggest-names on {@code target}. The target goes in a UTF-8 file: a
	 * JVM whose system encoding is not UTF-8 would turn the non-ASCII names
	 * obfuscators use into '?' in the command's arguments.
	 */
	private JsonObject run(File apk, String target, String model, String effort, String... extra)
			throws IOException, InterruptedException {
		Path targets = Files.createTempFile("deoptfuscator-target-", ".txt");
		try {
			Files.write(targets, (target + "\n").getBytes(StandardCharsets.UTF_8));
			List<String> args = new ArrayList<>(Arrays.asList("suggest-names", apk.getPath(),
					"--targets-file", targets.toString(), "--cache-dir", deoptfuscator.cacheDir().toString(),
					"--json"));
			if (model != null && !model.isEmpty()) {
				args.add("--model");
				args.add(model);
			}
			if (effort != null && !effort.isEmpty()) {
				args.add("--effort");
				args.add(effort);
			}
			args.addAll(Arrays.asList(extra));
			return deoptfuscator.runJson(args);
		} finally {
			Files.deleteIfExists(targets);
		}
	}

	/** The single APK among jadx's inputs, or null. */
	static File apk(List<File> inputs) {
		File found = null;
		for (File f : inputs) {
			if (f.getName().toLowerCase(Locale.ROOT).endsWith(".apk")) {
				if (found != null) {
					return null; // TODO: tell which input a class comes from
				}
				found = f;
			}
		}
		return found;
	}

	/**
	 * The target suggest-names takes for a class, method or field, by its names
	 * in the file (jadx's renames aside), or null for any other node.
	 */
	static String target(JavaNode node) {
		if (node instanceof JavaClass) {
			return descriptor((JavaClass) node);
		}
		if (node instanceof JavaMethod) {
			JavaMethod m = (JavaMethod) node;
			return descriptor(m.getDeclaringClass()) + "->" + m.getMethodNode().getMethodInfo().getShortId();
		}
		if (node instanceof JavaField) {
			JavaField f = (JavaField) node;
			FieldInfo info = f.getFieldNode().getFieldInfo();
			return descriptor(f.getDeclaringClass()) + "->" + info.getName() + ":" + TypeGen.signature(info.getType());
		}
		return null;
	}

	private static String descriptor(JavaClass cls) {
		return TypeGen.signature(cls.getClassNode().getClassInfo().getType());
	}

	/**
	 * The nodes a suggestion for {@code node} can name, by target: a class and
	 * its methods and fields, or the method or field itself.
	 */
	static Map<String, JavaNode> nodes(JavaNode node) {
		Map<String, JavaNode> out = new LinkedHashMap<>();
		out.put(target(node), node);
		if (node instanceof JavaClass) {
			JavaClass cls = (JavaClass) node;
			for (JavaMethod m : cls.getMethods()) {
				out.put(target(m), m);
			}
			for (JavaField f : cls.getFields()) {
				out.put(target(f), f);
			}
		}
		return out;
	}

	private static final Set<String> RESERVED = new HashSet<>(Arrays.asList(
			"abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class", "const",
			"continue", "default", "do", "double", "else", "enum", "extends", "false", "final", "finally",
			"float", "for", "goto", "if", "implements", "import", "instanceof", "int", "interface", "long",
			"native", "new", "null", "package", "private", "protected", "public", "return", "short",
			"static", "strictfp", "super", "switch", "synchronized", "this", "throw", "throws", "transient",
			"true", "try", "void", "volatile", "while", "_"));

	/** Whether {@code name} can be a simple Java name (no package, no '$'). */
	static boolean usableName(String name) {
		if (name.isEmpty() || RESERVED.contains(name) || !Character.isJavaIdentifierStart(name.charAt(0))) {
			return false;
		}
		for (int i = 1; i < name.length(); i++) {
			if (!Character.isJavaIdentifierPart(name.charAt(i))) {
				return false;
			}
		}
		return name.indexOf('$') < 0;
	}
}
