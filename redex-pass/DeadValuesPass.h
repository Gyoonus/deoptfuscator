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
 * Removes dead values: instructions that only compute a register (constant
 * loads, moves and integer arithmetic that cannot throw) whose result no
 * instruction reads. It is the part of LocalDcePass that deobfuscated code
 * needs on dex 037 to 039 input, where Redex does not run LocalDcePass yet.
 *
 * After DeoptfuscatorPass and ConstantPropagationPass, each folded predicate
 * leaves constant loads behind: the counter's value, its arithmetic and the
 * parity test, all replaced by constants that nothing reads any more, and
 * <clinit>'s stores of the removed counters' initial values.
 *
 * An instruction is removed only if it is on the list in DeadValuesPass.cpp,
 * which holds instructions that write one register and nothing else: they
 * read only registers or a literal, never throw, never touch the heap,
 * never call and never load a class. Removing one whose register is dead
 * (by Redex's liveness analysis) cannot change what the method does, so
 * no feature of a dex version matters: call sites, method handles and
 * interface methods are never removed or read.
 */
class DeadValuesPass : public Pass {
 public:
  DeadValuesPass() : Pass("DeoptfuscatorDeadValuesPass") {}

  std::string get_config_doc() override {
    return "Removes constant loads, moves and integer arithmetic that cannot "
           "throw whose results are never read. Unlike LocalDcePass it "
           "removes nothing else, so it runs on every dex version Redex "
           "reads.";
  }

  // It removes only the instructions on its list, none of which a dex
  // version after 035 added or changed.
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

  void run_pass(DexStoresVector&, ConfigFiles&, PassManager&) override;
};
