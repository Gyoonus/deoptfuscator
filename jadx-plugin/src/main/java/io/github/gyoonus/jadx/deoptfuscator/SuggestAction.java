package io.github.gyoonus.jadx.deoptfuscator;

import java.awt.BorderLayout;
import java.awt.Dialog;
import java.awt.Dimension;
import java.awt.event.MouseEvent;
import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.function.Consumer;
import java.util.function.Function;

import javax.swing.BorderFactory;
import javax.swing.JDialog;
import javax.swing.JLabel;
import javax.swing.JOptionPane;
import javax.swing.JPanel;
import javax.swing.JProgressBar;
import javax.swing.JScrollPane;
import javax.swing.JTable;
import javax.swing.JTextArea;
import javax.swing.WindowConstants;
import javax.swing.table.DefaultTableModel;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import jadx.api.JavaNode;
import jadx.api.metadata.ICodeNodeRef;
import jadx.api.plugins.JadxPluginContext;
import jadx.api.plugins.events.types.NodeRenamedByUser;
import jadx.api.plugins.gui.JadxGuiContext;

/**
 * jadx-gui's "Suggest names with Claude" action on a class, method or field:
 * estimate the cost (nothing is sent), let the user pick a model or cancel,
 * ask, then rename the checked suggestions in jadx (saved with the project).
 */
final class SuggestAction implements Function<ICodeNodeRef, Boolean>, Consumer<ICodeNodeRef> {
	static final String TITLE = "Suggest names with Claude";
	private static final Logger LOG = LoggerFactory.getLogger(SuggestAction.class);

	private final JadxPluginContext context;
	private final JadxGuiContext gui;
	private final NameSuggester suggester;
	private final DeoptfuscatorOptions options;

	SuggestAction(JadxPluginContext context, NameSuggester suggester, DeoptfuscatorOptions options) {
		this.context = context;
		this.gui = context.getGuiContext();
		this.suggester = suggester;
		this.options = options;
	}

	/** Whether the action applies to the node under the caret. */
	@Override
	public Boolean apply(ICodeNodeRef ref) {
		JavaNode node = node(ref);
		return node != null && NameSuggester.target(node) != null;
	}

	@Override
	public void accept(ICodeNodeRef ref) {
		JavaNode node = node(ref);
		String target = node == null ? null : NameSuggester.target(node);
		if (target == null) {
			return;
		}
		File apk = NameSuggester.apk(context.getArgs().getInputFiles());
		if (apk == null) {
			message("Suggesting names works when jadx has opened one APK.", JOptionPane.WARNING_MESSAGE);
			return;
		}
		background("Estimating the cost; nothing is sent yet (Deoptfuscator runs first if needed)...",
				() -> suggester.estimate(apk, target, options.getModel()),
				est -> confirm(node, apk, target, est));
	}

	private JavaNode node(ICodeNodeRef ref) {
		if (ref == null) {
			return null;
		}
		try {
			return context.getDecompiler().getJavaNodeByRef(ref);
		} catch (RuntimeException e) {
			return null;
		}
	}

	private void confirm(JavaNode node, File apk, String target, NameSuggester.Estimate est) {
		List<String> labels = new ArrayList<>();
		List<String> models = new ArrayList<>();
		String fixed = options.getModel();
		if (fixed.isEmpty()) {
			for (String line : est.models()) {
				labels.add(capitalize(line) + (line.equals(est.defaultModel) ? " (default)" : "")
						+ String.format(Locale.ROOT, ", about $%.2f", est.costUsd.get(line)));
				models.add(line);
			}
		} else {
			Double cost = est.costUsd.isEmpty() ? null : est.costUsd.values().iterator().next();
			labels.add(fixed + (cost == null ? "" : String.format(Locale.ROOT, ", about $%.2f", cost)));
			models.add(fixed);
		}
		labels.add("Cancel");
		String text = String.format(Locale.ROOT,
				"Ask Claude for %d name(s) in %s?%n%n"
						+ "This sends the code of %d class famil%s (about %,d input tokens)%n"
						+ "to the Claude API with your own credentials%n"
						+ "(ANTHROPIC_API_KEY, or a sign-in with `ant auth login`).%n"
						+ "The code is Deoptfuscator's output. Costs are rough list-price estimates.%n%n"
						+ "Choose a model:",
				est.identifiers, node.getFullName(), est.requests, est.requests == 1 ? "y" : "ies", est.inputTokens);
		// The default model's button has the focus when the command named one
		// (a fixed model's is the only one); otherwise Cancel has it.
		boolean preselect = !fixed.isEmpty() || est.defaultModel != null && est.costUsd.containsKey(est.defaultModel);
		int choice = JOptionPane.showOptionDialog(gui.getMainFrame(), text, TITLE, JOptionPane.DEFAULT_OPTION,
				JOptionPane.QUESTION_MESSAGE, null, labels.toArray(), labels.get(preselect ? 0 : labels.size() - 1));
		if (choice < 0 || choice >= models.size()) {
			return;
		}
		String model = models.get(choice);
		background("Asking Claude (" + model + ")...",
				() -> suggester.suggest(apk, target, model, options.getEffort()),
				result -> show(node, result));
	}

	private void show(JavaNode node, NameSuggester.Result result) {
		Map<String, JavaNode> nodes = NameSuggester.nodes(node);
		List<JavaNode> rowNodes = new ArrayList<>();
		List<String> notes = new ArrayList<>(result.problems);
		DefaultTableModel table = new DefaultTableModel(new String[] { "Rename", "Kind", "Name in jadx", "Suggestion",
				"Reason" }, 0) {
			@Override
			public Class<?> getColumnClass(int column) {
				return column == 0 ? Boolean.class : String.class;
			}

			@Override
			public boolean isCellEditable(int row, int column) {
				return column == 0 || column == 3;
			}
		};
		for (NameSuggester.Suggestion s : result.suggestions) {
			JavaNode n = nodes.get(s.descriptor);
			if (n == null) {
				notes.add(s.descriptor + ": not found in jadx");
			} else if (!NameSuggester.usableName(s.name)) {
				notes.add(n.getName() + ": \"" + s.name + "\" is not a simple Java name");
			} else {
				table.addRow(new Object[] { Boolean.TRUE, s.kind, n.getName(), s.name, s.reason });
				rowNodes.add(n);
			}
		}
		if (rowNodes.isEmpty()) {
			message("No name to apply." + (notes.isEmpty() ? "" : "\n" + String.join("\n", notes)),
					JOptionPane.INFORMATION_MESSAGE);
			return;
		}
		JTable view = new JTable(table) {
			@Override
			public String getToolTipText(MouseEvent e) {
				int row = rowAtPoint(e.getPoint());
				int column = columnAtPoint(e.getPoint());
				Object value = row < 0 || column < 2 ? null : getValueAt(row, column);
				return value == null ? null : value.toString();
			}
		};
		view.getColumnModel().getColumn(0).setMaxWidth(70);
		view.getColumnModel().getColumn(1).setMaxWidth(70);
		JScrollPane scroll = new JScrollPane(view);
		scroll.setPreferredSize(new Dimension(900, Math.min(420, 60 + 22 * rowNodes.size())));
		JPanel panel = new JPanel(new BorderLayout(0, 8));
		panel.add(new JLabel("Suggestions from " + result.model + ". Checked rows are renamed in jadx"
				+ " (saved with the jadx project); you can edit a suggestion first."), BorderLayout.NORTH);
		panel.add(scroll, BorderLayout.CENTER);
		if (!notes.isEmpty()) {
			JTextArea area = new JTextArea("Not shown:\n" + String.join("\n", notes));
			area.setEditable(false);
			area.setOpaque(false);
			panel.add(area, BorderLayout.SOUTH);
		}
		int ok = JOptionPane.showConfirmDialog(gui.getMainFrame(), panel, TITLE, JOptionPane.OK_CANCEL_OPTION,
				JOptionPane.PLAIN_MESSAGE);
		if (view.isEditing()) {
			view.getCellEditor().stopCellEditing();
		}
		if (ok != JOptionPane.OK_OPTION) {
			return;
		}
		for (int i = 0; i < rowNodes.size(); i++) {
			String name = String.valueOf(table.getValueAt(i, 3)).trim();
			if (Boolean.TRUE.equals(table.getValueAt(i, 0)) && NameSuggester.usableName(name)) {
				JavaNode n = rowNodes.get(i);
				context.events().send(new NodeRenamedByUser(n.getCodeNodeRef(), n.getName(), name));
			}
		}
	}

	/** Runs {@code work} off the UI thread with a progress window, then {@code done} on it. */
	private <T> void background(String text, Callable<T> work, Consumer<T> done) {
		JDialog progress = progress(text);
		progress.setVisible(true);
		Thread thread = new Thread(() -> {
			try {
				T result = work.call();
				gui.uiRun(() -> {
					progress.dispose();
					done.accept(result);
				});
			} catch (InterruptedException e) {
				Thread.currentThread().interrupt();
				gui.uiRun(progress::dispose);
			} catch (Exception e) {
				LOG.warn("Deoptfuscator: {} failed", TITLE, e);
				gui.uiRun(() -> {
					progress.dispose();
					message(String.valueOf(e.getMessage()), JOptionPane.ERROR_MESSAGE);
				});
			}
		}, "deoptfuscator-suggest");
		thread.setDaemon(true);
		thread.start();
	}

	private JDialog progress(String text) {
		JDialog dialog = new JDialog(gui.getMainFrame(), TITLE, Dialog.ModalityType.MODELESS);
		JProgressBar bar = new JProgressBar();
		bar.setIndeterminate(true);
		JPanel panel = new JPanel(new BorderLayout(0, 8));
		panel.setBorder(BorderFactory.createEmptyBorder(12, 12, 12, 12));
		panel.add(new JLabel(text), BorderLayout.NORTH);
		panel.add(bar, BorderLayout.CENTER);
		dialog.setContentPane(panel);
		dialog.setDefaultCloseOperation(WindowConstants.DISPOSE_ON_CLOSE);
		dialog.pack();
		dialog.setLocationRelativeTo(gui.getMainFrame());
		return dialog;
	}

	private void message(String text, int type) {
		JOptionPane.showMessageDialog(gui.getMainFrame(), text, TITLE, type);
	}

	private static String capitalize(String s) {
		return s.isEmpty() ? s : Character.toUpperCase(s.charAt(0)) + s.substring(1);
	}
}
