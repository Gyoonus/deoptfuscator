package io.github.gyoonus.jadx.deoptfuscator;

import jadx.api.plugins.options.impl.BasePluginOptionsBuilder;

public class DeoptfuscatorOptions extends BasePluginOptionsBuilder {
	private boolean enable;
	private String path;
	private int timeout;

	@Override
	public void registerOptions() {
		boolOption(DeoptfuscatorPlugin.PLUGIN_ID + ".enable")
				.description("deobfuscate APKs with the deoptfuscator command before loading them")
				.defaultValue(true)
				.setter(v -> enable = v);
		strOption(DeoptfuscatorPlugin.PLUGIN_ID + ".path")
				.description("path to the deoptfuscator command"
						+ " (default: search PATH, /opt/homebrew/bin, /usr/local/bin and ~/.local/bin)")
				.defaultValue("")
				.setter(v -> path = v);
		intOption(DeoptfuscatorPlugin.PLUGIN_ID + ".timeout")
				.description("seconds to wait for deoptfuscator on one APK")
				.defaultValue(600)
				.setter(v -> timeout = v);
	}

	public boolean isEnable() {
		return enable;
	}

	public String getPath() {
		return path;
	}

	public int getTimeout() {
		return timeout;
	}
}
