/*
 * Deoptfuscator v2: control-flow deobfuscation as a Redex pass.
 *
 * Copyright (c) 2020-2026 Deoptfuscator authors. MIT License.
 */

#include "DeadValuesPass.h"

#include <atomic>
#include <vector>

#include "ControlFlow.h"
#include "DexUtil.h"
#include "IRCode.h"
#include "IRInstruction.h"
#include "Liveness.h"
#include "PassManager.h"
#include "Trace.h"
#include "Walkers.h"

namespace {

// Instructions that write one register and do nothing else: they read only
// registers or a literal, never throw, never touch the heap, never call and
// never load a class. Integer division and remainder are left out (they
// throw on zero), and so is everything that has a move-result-pseudo.
bool only_computes(const IRInstruction* insn) {
  switch (insn->opcode()) {
  case OPCODE_CONST:
  case OPCODE_CONST_WIDE:
  case OPCODE_MOVE:
  case OPCODE_MOVE_WIDE:
  case OPCODE_MOVE_OBJECT:
  case OPCODE_NEG_INT:
  case OPCODE_NOT_INT:
  case OPCODE_NEG_LONG:
  case OPCODE_NOT_LONG:
  case OPCODE_INT_TO_LONG:
  case OPCODE_INT_TO_BYTE:
  case OPCODE_INT_TO_CHAR:
  case OPCODE_INT_TO_SHORT:
  case OPCODE_LONG_TO_INT:
  case OPCODE_ADD_INT:
  case OPCODE_SUB_INT:
  case OPCODE_MUL_INT:
  case OPCODE_AND_INT:
  case OPCODE_OR_INT:
  case OPCODE_XOR_INT:
  case OPCODE_SHL_INT:
  case OPCODE_SHR_INT:
  case OPCODE_USHR_INT:
  case OPCODE_ADD_LONG:
  case OPCODE_SUB_LONG:
  case OPCODE_MUL_LONG:
  case OPCODE_AND_LONG:
  case OPCODE_OR_LONG:
  case OPCODE_XOR_LONG:
  case OPCODE_SHL_LONG:
  case OPCODE_SHR_LONG:
  case OPCODE_USHR_LONG:
  case OPCODE_CMP_LONG:
  case OPCODE_ADD_INT_LIT:
  case OPCODE_RSUB_INT_LIT:
  case OPCODE_MUL_INT_LIT:
  case OPCODE_AND_INT_LIT:
  case OPCODE_OR_INT_LIT:
  case OPCODE_XOR_INT_LIT:
  case OPCODE_SHL_INT_LIT:
  case OPCODE_SHR_INT_LIT:
  case OPCODE_USHR_INT_LIT:
    return true;
  default:
    return false;
  }
}

// Removes the dead values of one method, until none is left: removing one
// can make the values it read dead. Returns how many it removed.
size_t remove_dead_values(cfg::ControlFlowGraph& cfg) {
  size_t removed = 0;
  bool changed = true;
  while (changed) {
    changed = false;
    cfg.calculate_exit_block();
    LivenessFixpointIterator liveness(cfg);
    liveness.run(LivenessDomain());
    std::vector<cfg::InstructionIterator> dead;
    for (auto* block : cfg.blocks()) {
      // Walk the block backward from what is live at its end.
      auto live = liveness.get_live_out_vars_at(block);
      for (auto it = block->rbegin(); it != block->rend(); ++it) {
        if (it->type != MFLOW_OPCODE) {
          continue;
        }
        auto* insn = it->insn;
        if (only_computes(insn) && !live.contains(insn->dest())) {
          dead.push_back(block->to_cfg_instruction_iterator(*it));
        }
        liveness.analyze_instruction(insn, &live);
      }
    }
    for (const auto& it : dead) {
      cfg.remove_insn(it);
      removed++;
      changed = true;
    }
  }
  return removed;
}

} // namespace

void DeadValuesPass::run_pass(DexStoresVector& stores,
                              ConfigFiles& /*conf*/,
                              PassManager& mgr) {
  auto scope = build_class_scope(stores);
  std::atomic<size_t> removed{0};
  walk::parallel::code(scope, [&](DexMethod*, IRCode& code) {
    removed += remove_dead_values(code.cfg());
  });
  mgr.incr_metric("dead_values_removed", removed.load());
  TRACE(PM, 1, "[deoptfuscator] %zu dead values removed", removed.load());
}

static DeadValuesPass s_pass;
