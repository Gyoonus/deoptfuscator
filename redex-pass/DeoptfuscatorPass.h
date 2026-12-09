/*
 * Deoptfuscator v2: control-flow deobfuscation as a Redex pass.
 *
 * Copyright (c) 2020-2026 Deoptfuscator authors. MIT License.
 */

#pragma once

#include <string>

#include "DexVersion.h"
#include "Pass.h"

/*
 * The control-flow obfuscation handled here inserts opaque predicates driven
 * by `private static int` "counter" fields. Counters are updated from each
 * other with parity-preserving arithmetic (e.g. `b = (a + 21) % 128` where `a`
 * is always odd and `b` always even), and branches test the parity of such
 * values (`if ((a + 21) % 2 != 0)`). Only one side of each branch is the
 * original code; the parity invariant guarantees it is always taken.
 *
 * The pass rewrites a counter only when that is provably
 * semantics-preserving:
 *  - it is a non-final, non-volatile `private static int` field;
 *  - values read from it flow only through parity-preserving integer
 *    arithmetic into if-eqz / if-nez parity tests (of `x % 2` or `x & 1`)
 *    and into writes to other counters;
 *  - values written to it are computed only from constants and counters;
 *  - every write keeps the parity of the value <clinit> initializes it with
 *    (checked by evaluating the written expression over parities), if its
 *    parity can reach a parity test;
 *  - it cannot be read before <clinit> has initialized it; and
 *  - no method handle names it (a field handle reads or writes a field
 *    without a field instruction, so the analysis would not see it).
 * Then the counter's parity is the same at every read, so every read is
 * replaced by the initial value and every write is deleted, together with the
 * field. Constant propagation and dead code elimination, run as later passes,
 * fold the predicates and drop the dead branches.
 *
 * The pass writes a report of the fields it removed and of the candidates it
 * kept (with the reason) to the Redex meta directory.
 */
class DeoptfuscatorPass : public Pass {
 public:
  DeoptfuscatorPass() : Pass("DeoptfuscatorPass") {}

  std::string get_config_doc() override {
    return "Removes opaque predicates that are driven by private static int "
           "counter fields whose parity never changes. Reads of the "
           "counters are replaced by their <clinit> values and writes are "
           "deleted; run ConstantPropagationPass and LocalDcePass afterwards "
           "to fold the predicates and remove the dead code.";
  }

  // Every dex version Redex reads: the pass only rewrites sget and sput of
  // its own candidates, and keeps any candidate that a method handle names
  // (see DexMethodHandle.h). Values that reach other instructions, call
  // sites included, keep their field.
  int pass_support_dex_version() override {
    return dex_version::kConstMethodHandles;
  }

  redex_properties::PropertyInteractions get_property_interactions()
      const override {
    using namespace redex_properties::interactions;
    using namespace redex_properties::names;
    return {
        {DexLimitsObeyed, Preserves},
        {NoResolvablePureRefs, Preserves},
        {InitialRenameClass, Preserves},
    };
  }

  void bind_config() override {
    bind("report", "deoptfuscator-report.json", m_report,
         "Name of the JSON report written to the Redex meta directory.");
  }

  void run_pass(DexStoresVector&, ConfigFiles&, PassManager&) override;

 private:
  std::string m_report;
};
