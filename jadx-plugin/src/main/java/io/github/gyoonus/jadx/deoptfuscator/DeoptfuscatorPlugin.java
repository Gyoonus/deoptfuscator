package io.github.gyoonus.jadx.deoptfuscator;

import java.io.File;
import java.util.List;

import jadx.api.JadxArgs;
import jadx.api.plugins.JadxPlugin;
import jadx.api.plugins.JadxPluginContext;
import jadx.api.plugins.JadxPluginInfo;
import jadx.api.plugins.JadxPluginInfoBuilder;
import jadx.api.plugins.gui.JadxGuiContext;

/**
 * Runs the deoptfuscator command on each APK before jadx loads it.
 *
 * <p>Plugins are initialized before jadx reads its input files, so the plugin
 * replaces an APK in the input list with the deobfuscated copy, and jadx's own
 * dex input loads that copy (classes and resources) in its place. The copy is
 * used only when the DeoptfuscatorPass removed at least one counter field: an
 * app without this obfuscation is loaded as it is.
 *
 * <p>In jadx-gui it also adds "Suggest names with Claude" to the code's
 * context menu ({@link SuggestAction}).
 */
public class DeoptfuscatorPlugin implements JadxPlugin {
	public static final String PLUGIN_ID = "deoptfuscator";

	private final DeoptfuscatorOptions options = new DeoptfuscatorOptions();

	@Override
	public JadxPluginInfo getPluginInfo() {
		return JadxPluginInfoBuilder.pluginId(PLUGIN_ID)
				.name("Deoptfuscator")
				.description("Remove counter-based opaque predicates from APKs before decompiling them,"
						+ " with the deoptfuscator command (a Redex pass that proves each removal safe)")
				.homepage("https://github.com/Gyoonus/deoptfuscator#use-in-jadx")
				.requiredJadxVersion("1.5.1, r2333")
				.build();
	}

	@Override
	public void init(JadxPluginContext context) {
		context.registerOptions(options);
		if (!options.isEnable()) {
			return;
		}
		JadxArgs args = context.getArgs();
		List<File> inputs = args.getInputFiles();
		if (inputs.isEmpty()) {
			// jadx also initializes plugins only to list their options.
			return;
		}
		Deobfuscator deobfuscator = new Deobfuscator(context.files().getPluginCacheDir(),
				options.getPath(), options.getTimeout());
		JadxGuiContext gui = context.getGuiContext();
		if (gui != null) {
			SuggestAction suggest = new SuggestAction(context, new NameSuggester(deobfuscator), options);
			gui.addPopupMenuAction(SuggestAction.TITLE, suggest, null, suggest);
		}
		List<File> replaced = deobfuscator.replaceInputs(inputs);
		if (replaced != inputs) {
			args.setInputFiles(replaced);
		}
	}
}
