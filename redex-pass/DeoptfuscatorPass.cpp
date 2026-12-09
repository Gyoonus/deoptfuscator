/*
 * Deoptfuscator v2: control-flow deobfuscation as a Redex pass.
 *
 * Copyright (c) 2020-2026 Deoptfuscator authors. MIT License.
 */

#include "DeoptfuscatorPass.h"

#include <fstream>
#include <map>
#include <optional>
#include <set>
#include <vector>

#include <json/json.h>

#include "CFGMutation.h"
#include "ConfigFiles.h"
#include "ControlFlow.h"
#include "DexAccess.h"
#include "DexClass.h"
#include "DexUtil.h"
#include "IRCode.h"
#include "IRInstruction.h"
#include "IRList.h"
#include "LiveRange.h"
#include "MethodUtil.h"
#include "PassManager.h"
#include "Resolver.h"
#include "Show.h"
#include "Trace.h"
#include "TypeUtil.h"
#include "Walkers.h"

namespace {

using FieldSet = std::set<DexField*, dexfields_comparator>;
// 0 or 1 when the parity of a value is known.
using Parity = std::optional<int>;

// Everything we learn about one candidate counter field.
struct FieldFacts {
  // Why the field is not removed; empty while it is still a candidate.
  std::string reason;
  // Constant that <clinit> initializes the field with, if any.
  std::optional<int64_t> clinit_value;
  // The field may be read before <clinit> has stored `clinit_value`.
  bool read_before_init{false};
  size_t reads{0};
  size_t writes{0};
  // if-eqz / if-nez that test the parity of values read from the field.
  size_t parity_tests{0};
  // Counters that values read from this field are written to.
  FieldSet flows_to;
  // Counters whose values are used to compute values written to this field.
  FieldSet flows_from;

  bool dropped() const { return !reason.empty(); }
  int64_t initial_value() const { return clinit_value.value_or(0); }
};

using FieldMap = std::map<DexField*, FieldFacts, dexfields_comparator>;

void drop(FieldFacts& facts, const std::string& reason) {
  if (facts.reason.empty()) {
    facts.reason = reason;
  }
}

bool is_candidate_field(const DexField* field) {
  return field != nullptr && field->is_concrete() && is_static(field) &&
         is_private(field) && !is_final(field) && !is_volatile(field) &&
         field->get_type() == type::_int();
}

/*
 * Integer operations whose result has a parity that only depends on the
 * parities of the operands. Counter values may only flow through these, so
 * that a parity test of the result gives the same answer whatever the
 * counter's value is, as long as its parity is the same.
 */
bool is_parity_function(const IRInstruction* insn) {
  switch (insn->opcode()) {
  case OPCODE_MOVE:
  case OPCODE_NEG_INT:
  case OPCODE_NOT_INT:
  case OPCODE_INT_TO_BYTE:
  case OPCODE_INT_TO_CHAR:
  case OPCODE_INT_TO_SHORT:
  case OPCODE_ADD_INT:
  case OPCODE_SUB_INT:
  case OPCODE_MUL_INT:
  case OPCODE_AND_INT:
  case OPCODE_OR_INT:
  case OPCODE_XOR_INT:
  case OPCODE_ADD_INT_LIT:
  case OPCODE_RSUB_INT_LIT:
  case OPCODE_MUL_INT_LIT:
  case OPCODE_AND_INT_LIT:
  case OPCODE_OR_INT_LIT:
  case OPCODE_XOR_INT_LIT:
  case OPCODE_SHL_INT_LIT:
    return true;
  case OPCODE_SHR_INT_LIT:
  case OPCODE_USHR_INT_LIT:
    return (insn->get_literal() & 31) == 0;
  case OPCODE_REM_INT_LIT:
    // x % d has the parity of x for any even d (and never throws).
    return insn->get_literal() != 0 && insn->get_literal() % 2 == 0;
  default:
    return false;
  }
}

// Parity of the result of `insn` given the parities of its operands.
Parity apply_parity(const IRInstruction* insn, Parity a, Parity b) {
  auto lit = [&] { return static_cast<int>(insn->get_literal() & 1); };
  switch (insn->opcode()) {
  case OPCODE_MOVE:
  case OPCODE_NEG_INT:
  case OPCODE_INT_TO_BYTE:
  case OPCODE_INT_TO_CHAR:
  case OPCODE_INT_TO_SHORT:
  case OPCODE_REM_INT_LIT:
    return a;
  case OPCODE_SHR_INT_LIT:
  case OPCODE_USHR_INT_LIT:
    return (insn->get_literal() & 31) == 0 ? a : std::nullopt;
  case OPCODE_NOT_INT:
    return a ? Parity(*a ^ 1) : std::nullopt;
  case OPCODE_ADD_INT:
  case OPCODE_SUB_INT:
  case OPCODE_XOR_INT:
    return a && b ? Parity(*a ^ *b) : std::nullopt;
  case OPCODE_MUL_INT:
  case OPCODE_AND_INT:
    if ((a && *a == 0) || (b && *b == 0)) {
      return 0;
    }
    return a && b ? Parity(1) : std::nullopt;
  case OPCODE_OR_INT:
    if ((a && *a == 1) || (b && *b == 1)) {
      return 1;
    }
    return a && b ? Parity(0) : std::nullopt;
  case OPCODE_ADD_INT_LIT:
  case OPCODE_RSUB_INT_LIT:
  case OPCODE_XOR_INT_LIT:
    return a ? Parity(*a ^ lit()) : std::nullopt;
  case OPCODE_MUL_INT_LIT:
  case OPCODE_AND_INT_LIT:
    if (lit() == 0) {
      return 0;
    }
    return a;
  case OPCODE_OR_INT_LIT:
    if (lit() == 1) {
      return 1;
    }
    return a;
  case OPCODE_SHL_INT_LIT:
    return (insn->get_literal() & 31) == 0 ? a : Parity(0);
  default:
    return std::nullopt;
  }
}

// Per-method view: def-use / use-def chains plus the link between a
// may-throw instruction and its move-result-pseudo.
struct MethodView {
  explicit MethodView(cfg::ControlFlowGraph& cfg)
      : chains(cfg, /* ignore_unreachable */ true),
        def_use(chains.get_def_use_chains()),
        use_def(chains.get_use_def_chains()) {
    IRInstruction* prev = nullptr;
    for (auto& mie : cfg::InstructionIterable(cfg)) {
      auto* insn = mie.insn;
      if (prev != nullptr && opcode::is_a_move_result_pseudo(insn->opcode())) {
        pseudo_of[prev] = insn;
        primary_of[insn] = prev;
      }
      prev = insn;
    }
  }

  // The instruction that defines the result register of `insn`.
  IRInstruction* result_def(IRInstruction* insn) const {
    if (insn->has_dest()) {
      return insn;
    }
    auto it = pseudo_of.find(insn);
    return it == pseudo_of.end() ? nullptr : it->second;
  }

  // The instruction that computes the value `def` defines.
  IRInstruction* producer(IRInstruction* def) const {
    if (!opcode::is_a_move_result_pseudo(def->opcode())) {
      return def;
    }
    auto it = primary_of.find(def);
    return it == primary_of.end() ? nullptr : it->second;
  }

  // The single constant reaching operand `src` of `insn`, if that is all.
  IRInstruction* constant_operand(IRInstruction* insn, src_index_t src) const {
    auto it = use_def.find(live_range::Use{insn, src});
    if (it == use_def.end() || it->second.size() != 1) {
      return nullptr;
    }
    auto* def = *it->second.begin();
    return def->opcode() == OPCODE_CONST ? def : nullptr;
  }

  live_range::Chains chains;
  live_range::DefUseChains def_use;
  live_range::UseDefChains use_def;
  UnorderedMap<IRInstruction*, IRInstruction*> pseudo_of;
  UnorderedMap<IRInstruction*, IRInstruction*> primary_of;
};

DexField* candidate_of(const IRInstruction* insn, const FieldMap& fields) {
  auto* field = resolve_field(insn->get_field(), FieldSearch::Static);
  return field != nullptr && fields.count(field) ? field : nullptr;
}

bool is_parity_test_value(const MethodView& view, IRInstruction* def) {
  auto* producer = view.producer(def);
  if (producer == nullptr) {
    return false;
  }
  auto op = producer->opcode();
  auto lit = producer->has_literal() ? producer->get_literal() : 0;
  // x % 2 is -1, 0 or 1, so only its zero-ness is a parity test.
  return (op == OPCODE_REM_INT_LIT && (lit == 2 || lit == -2)) ||
         (op == OPCODE_AND_INT_LIT && lit == 1);
}

// Follows a value read from counter `field` forward. It may only flow
// through parity functions into parity tests (if-eqz / if-nez of x % 2 or
// x & 1) and writes to other candidates. Returns why it escapes, or "".
std::string trace_read(const MethodView& view,
                       IRInstruction* def,
                       DexField* field,
                       FieldMap& fields) {
  auto& facts = fields.at(field);
  std::vector<IRInstruction*> work{def};
  UnorderedSet<IRInstruction*> seen{def};
  while (!work.empty()) {
    auto* cur = work.back();
    work.pop_back();
    auto uses_it = view.def_use.find(cur);
    if (uses_it == view.def_use.end()) {
      continue;
    }
    for (const auto& use : UnorderedIterable(uses_it->second)) {
      auto* user = use.insn;
      auto op = user->opcode();
      if (op == OPCODE_IF_EQZ || op == OPCODE_IF_NEZ) {
        if (!is_parity_test_value(view, cur)) {
          return "branch on more than its parity";
        }
        facts.parity_tests++;
        continue;
      }
      if (opcode::is_a_conditional_branch(op) || op == OPCODE_SWITCH) {
        return "branch on more than its parity";
      }
      if (op == OPCODE_SPUT && use.src_index == 0) {
        auto* target = candidate_of(user, fields);
        if (target == nullptr) {
          return "stored to " + show(user->get_field());
        }
        facts.flows_to.insert(target);
        continue;
      }
      if (!is_parity_function(user)) {
        return "used by " + show(op);
      }
      auto* next = view.result_def(user);
      if (next == nullptr) {
        return "used by " + show(op);
      }
      if (seen.insert(next).second) {
        work.push_back(next);
      }
    }
  }
  return "";
}

// Follows the value written to counter `field` backward. It may only be
// computed from constants and other candidates. Returns false otherwise.
bool trace_write(const MethodView& view,
                 IRInstruction* sput,
                 DexField* field,
                 FieldMap& fields) {
  auto& facts = fields.at(field);
  std::vector<live_range::Use> work{{sput, 0}};
  UnorderedSet<IRInstruction*> seen;
  while (!work.empty()) {
    auto use = work.back();
    work.pop_back();
    auto defs_it = view.use_def.find(use);
    if (defs_it == view.use_def.end() || defs_it->second.empty()) {
      return false;
    }
    for (auto* def : defs_it->second) {
      if (!seen.insert(def).second || def->opcode() == OPCODE_CONST) {
        continue;
      }
      auto* producer = view.producer(def);
      if (producer == nullptr) {
        return false;
      }
      if (producer->opcode() == OPCODE_SGET) {
        auto* source = candidate_of(producer, fields);
        if (source == nullptr) {
          return false;
        }
        facts.flows_from.insert(source);
        continue;
      }
      if (!is_parity_function(producer)) {
        return false;
      }
      for (src_index_t i = 0; i < producer->srcs_size(); ++i) {
        work.push_back({producer, i});
      }
    }
  }
  return true;
}

// Parity of operand `src` of `insn`, given the parities of the counters.
Parity operand_parity(const MethodView& view,
                      IRInstruction* insn,
                      src_index_t src,
                      const std::map<DexField*, int, dexfields_comparator>&
                          counter_parity,
                      UnorderedSet<IRInstruction*>& visiting) {
  auto defs_it = view.use_def.find(live_range::Use{insn, src});
  if (defs_it == view.use_def.end() || defs_it->second.empty()) {
    return std::nullopt;
  }
  Parity result;
  for (auto* def : defs_it->second) {
    Parity p;
    auto* producer = view.producer(def);
    if (producer == nullptr || !visiting.insert(def).second) {
      return std::nullopt; // unknown, or a loop we do not try to solve
    }
    if (producer->opcode() == OPCODE_CONST) {
      p = static_cast<int>(producer->get_literal() & 1);
    } else if (producer->opcode() == OPCODE_SGET) {
      auto* field = resolve_field(producer->get_field(), FieldSearch::Static);
      auto it = field == nullptr ? counter_parity.end()
                                 : counter_parity.find(field);
      if (it != counter_parity.end()) {
        p = it->second;
      }
    } else if (is_parity_function(producer)) {
      Parity a = operand_parity(view, producer, 0, counter_parity, visiting);
      Parity b = producer->srcs_size() > 1
                     ? operand_parity(view, producer, 1, counter_parity,
                                      visiting)
                     : std::nullopt;
      p = apply_parity(producer, a, b);
    }
    visiting.erase(def);
    if (!p || (result && *result != *p)) {
      return std::nullopt;
    }
    result = p;
  }
  return result;
}

// In <clinit>, finds reads of counters that may happen before <clinit> has
// stored their initial constant: direct reads, and any code that may run
// before (invokes, other classes' initializers).
void check_clinit_order(DexMethod* clinit,
                        cfg::ControlFlowGraph& cfg,
                        const MethodView& view,
                        FieldMap& fields) {
  // The constant stores that initialize counters of this class.
  UnorderedMap<IRInstruction*, DexField*> init_stores;
  FieldSet initialized_somewhere;
  for (auto& mie : cfg::InstructionIterable(cfg)) {
    auto* insn = mie.insn;
    if (insn->opcode() != OPCODE_SPUT) {
      continue;
    }
    auto* field = candidate_of(insn, fields);
    if (field != nullptr && field->get_class() == clinit->get_class() &&
        view.constant_operand(insn, 0) != nullptr) {
      init_stores[insn] = field;
      initialized_somewhere.insert(field);
    }
  }
  if (initialized_somewhere.empty()) {
    return;
  }

  // Forward "definitely initialized" analysis; a missing entry is "top".
  std::map<cfg::Block*, FieldSet> out;
  auto in_state = [&](cfg::Block* block) -> std::optional<FieldSet> {
    if (block == cfg.entry_block()) {
      return FieldSet();
    }
    std::optional<FieldSet> state;
    for (auto* edge : block->preds()) {
      auto it = out.find(edge->src());
      if (it == out.end()) {
        continue;
      }
      if (!state) {
        state = it->second;
      } else {
        FieldSet both;
        for (auto* f : *state) {
          if (it->second.count(f)) {
            both.insert(f);
          }
        }
        state = std::move(both);
      }
    }
    return state;
  };
  auto blocks = cfg.blocks();
  bool changed = true;
  while (changed) {
    changed = false;
    for (auto* block : blocks) {
      auto state = in_state(block);
      if (!state) {
        continue;
      }
      for (auto& mie : ir_list::InstructionIterable(block)) {
        auto it = init_stores.find(mie.insn);
        if (it != init_stores.end()) {
          state->insert(it->second);
        }
      }
      auto old = out.find(block);
      if (old == out.end() || old->second != *state) {
        out[block] = std::move(*state);
        changed = true;
      }
    }
  }

  auto mark_uninitialized = [&](const FieldSet& initialized) {
    for (auto* field : initialized_somewhere) {
      if (!initialized.count(field)) {
        fields.at(field).read_before_init = true;
      }
    }
  };
  for (auto* block : blocks) {
    auto state = in_state(block);
    if (!state) {
      continue;
    }
    for (auto& mie : ir_list::InstructionIterable(block)) {
      auto* insn = mie.insn;
      auto op = insn->opcode();
      auto store = init_stores.find(insn);
      if (store != init_stores.end()) {
        state->insert(store->second);
      } else if (op == OPCODE_SGET) {
        auto* field = candidate_of(insn, fields);
        if (field != nullptr && initialized_somewhere.count(field) &&
            !state->count(field)) {
          fields.at(field).read_before_init = true;
        }
      } else if (opcode::is_an_invoke(op) || op == OPCODE_NEW_INSTANCE ||
                 (opcode::is_an_sfield_op(op) &&
                  insn->get_field()->get_class() != clinit->get_class())) {
        // May run code (a callee or another class's initializer) that
        // reads a counter.
        mark_uninitialized(*state);
      }
    }
  }
}

// Phase 1: records reads, writes and <clinit> values of the candidates in
// one method. Returns true if the method writes a candidate.
bool analyze_method(DexMethod* method, IRCode& code, FieldMap& fields) {
  auto& cfg = code.cfg();
  bool writes_candidate = false;
  bool touches_candidate = false;
  for (auto& mie : cfg::InstructionIterable(cfg)) {
    if (opcode::is_an_sfield_op(mie.insn->opcode()) &&
        candidate_of(mie.insn, fields) != nullptr) {
      touches_candidate = true;
      break;
    }
  }
  if (!touches_candidate) {
    return false;
  }

  MethodView view(cfg);
  bool clinit = method::is_clinit(method);
  for (auto& mie : cfg::InstructionIterable(cfg)) {
    auto* insn = mie.insn;
    auto op = insn->opcode();
    if (!opcode::is_an_sfield_op(op)) {
      continue;
    }
    auto* field = candidate_of(insn, fields);
    if (field == nullptr) {
      continue;
    }
    auto& facts = fields.at(field);
    if (op == OPCODE_SGET) {
      facts.reads++;
      auto* def = view.result_def(insn);
      auto why = def == nullptr ? std::string("unreadable result")
                                : trace_read(view, def, field, fields);
      if (!why.empty()) {
        drop(facts, "value " + why + " in " + show(method));
      }
      continue;
    }
    if (op != OPCODE_SPUT) {
      drop(facts, "unexpected access in " + show(method));
      continue;
    }
    facts.writes++;
    writes_candidate = true;
    auto* constant = view.constant_operand(insn, 0);
    if (clinit && constant != nullptr &&
        method->get_class() == field->get_class()) {
      // <clinit> stores the initial value, then may update the counters
      // like any other method.
      if (facts.clinit_value &&
          *facts.clinit_value != constant->get_literal()) {
        drop(facts, "conflicting constants in <clinit>");
      }
      facts.clinit_value = constant->get_literal();
    } else if (!trace_write(view, insn, field, fields)) {
      drop(facts, "written from a non-counter value in " + show(method));
    }
  }
  if (clinit) {
    check_clinit_order(method, cfg, view, fields);
  }
  return writes_candidate;
}

bool is_init_store(DexMethod* method,
                   const MethodView& view,
                   IRInstruction* sput,
                   DexField* field) {
  return method::is_clinit(method) &&
         method->get_class() == field->get_class() &&
         view.constant_operand(sput, 0) != nullptr;
}

// Phases 2 and 3: keeps the candidates that are closed under the field flow
// graph and whose parity provably never changes when it matters.
FieldSet select_counters(FieldMap& fields,
                         const std::vector<DexMethod*>& writers) {
  FieldSet selected;
  for (auto& [field, facts] : fields) {
    if (facts.dropped()) {
      continue;
    }
    if (facts.reads == 0 && facts.flows_from.empty()) {
      drop(facts, "not a counter (never read, not written from counters)");
      continue;
    }
    if (facts.read_before_init && (facts.initial_value() & 1) != 0) {
      drop(facts, "may be read before <clinit> initializes it");
      continue;
    }
    selected.insert(field);
  }

  bool changed = true;
  while (changed) {
    changed = false;
    // Values read from a selected counter may only reach selected counters,
    // and only selected counters may feed them.
    for (auto* field : FieldSet(selected)) {
      auto& facts = fields.at(field);
      for (auto* other : facts.flows_to) {
        if (!selected.count(other)) {
          drop(facts, "flows into " + show(other) + ", which is kept");
          break;
        }
      }
      for (auto* other : facts.flows_from) {
        if (!facts.dropped() && !selected.count(other)) {
          drop(facts, "computed from " + show(other) + ", which is kept");
        }
      }
      if (facts.dropped()) {
        selected.erase(field);
        changed = true;
      }
    }
    if (changed) {
      continue;
    }

    // Counters whose parity reaches a parity test, directly or through
    // other counters, must keep the parity of their initial value.
    FieldSet needs_parity;
    for (auto* field : selected) {
      if (fields.at(field).parity_tests > 0) {
        needs_parity.insert(field);
      }
    }
    bool grew = true;
    while (grew) {
      grew = false;
      for (auto* field : selected) {
        if (needs_parity.count(field)) {
          continue;
        }
        for (auto* other : fields.at(field).flows_to) {
          if (needs_parity.count(other)) {
            needs_parity.insert(field);
            grew = true;
            break;
          }
        }
      }
    }
    if (needs_parity.empty()) {
      break;
    }

    std::map<DexField*, int, dexfields_comparator> counter_parity;
    for (auto* field : selected) {
      counter_parity[field] =
          static_cast<int>(fields.at(field).initial_value() & 1);
    }
    for (auto* method : writers) {
      auto& cfg = method->get_code()->cfg();
      std::optional<MethodView> view;
      for (auto& mie : cfg::InstructionIterable(cfg)) {
        auto* insn = mie.insn;
        if (insn->opcode() != OPCODE_SPUT) {
          continue;
        }
        auto* field = resolve_field(insn->get_field(), FieldSearch::Static);
        if (field == nullptr || !needs_parity.count(field) ||
            !selected.count(field)) {
          continue;
        }
        if (!view) {
          view.emplace(cfg);
        }
        if (is_init_store(method, *view, insn, field)) {
          continue;
        }
        UnorderedSet<IRInstruction*> visiting;
        auto parity = operand_parity(*view, insn, 0, counter_parity, visiting);
        if (!parity || *parity != counter_parity.at(field)) {
          drop(fields.at(field),
               "a write in " + show(method) + " may change its parity");
          selected.erase(field);
          changed = true;
        }
      }
    }
  }
  return selected;
}

struct TransformStats {
  size_t reads_replaced{0};
  size_t writes_removed{0};
};

// Replaces reads of the selected counters by their initial values and removes
// writes to them.
TransformStats transform_method(
    IRCode& code,
    const std::map<DexField*, int64_t, dexfields_comparator>& values) {
  TransformStats stats;
  auto& cfg = code.cfg();
  cfg::CFGMutation mutation(cfg);
  auto iterable = cfg::InstructionIterable(cfg);
  for (auto it = iterable.begin(); it != iterable.end(); ++it) {
    auto* insn = it->insn;
    auto op = insn->opcode();
    if (op != OPCODE_SGET && op != OPCODE_SPUT) {
      continue;
    }
    auto* field = resolve_field(insn->get_field(), FieldSearch::Static);
    auto value_it = field == nullptr ? values.end() : values.find(field);
    if (value_it == values.end()) {
      continue;
    }
    if (op == OPCODE_SGET) {
      auto move_result = cfg.move_result_of(it);
      always_assert(!move_result.is_end());
      auto* constant = new IRInstruction(OPCODE_CONST);
      constant->set_dest(move_result->insn->dest());
      constant->set_literal(value_it->second);
      mutation.replace(it, {constant});
      stats.reads_replaced++;
    } else {
      mutation.remove(it);
      stats.writes_removed++;
    }
  }
  mutation.flush();
  return stats;
}

} // namespace

void DeoptfuscatorPass::run_pass(DexStoresVector& stores,
                                 ConfigFiles& conf,
                                 PassManager& mgr) {
  auto scope = build_class_scope(stores);

  FieldMap fields;
  for (auto* cls : scope) {
    for (auto* field : cls->get_sfields()) {
      if (is_candidate_field(field)) {
        fields.emplace(field, FieldFacts());
      }
    }
  }

  // A field handle reads or writes its field without a field instruction,
  // which the analysis below would miss. Keep every candidate one names.
  auto pins = method::gather_method_handle_pins(scope);
  for (auto& [field, facts] : fields) {
    if (pins.contains(field)) {
      drop(facts, "named by a method handle");
    }
  }

  std::vector<DexMethod*> writers;
  walk::code(scope, [&](DexMethod* method, IRCode& code) {
    if (!code.cfg_built()) {
      code.build_cfg();
    }
    if (analyze_method(method, code, fields)) {
      writers.push_back(method);
    }
  });

  // Propagate drops through the flow graph inside select_counters.
  auto selected = select_counters(fields, writers);

  std::map<DexField*, int64_t, dexfields_comparator> values;
  size_t parity_tests = 0;
  Json::Value removed(Json::arrayValue);
  for (auto* field : selected) {
    const auto& facts = fields.at(field);
    values.emplace(field, facts.initial_value());
    parity_tests += facts.parity_tests;
    Json::Value json;
    json["field"] = show(field);
    json["value"] = Json::Int64(facts.initial_value());
    json["reads"] = Json::UInt64(facts.reads);
    json["writes"] = Json::UInt64(facts.writes);
    json["parity_tests"] = Json::UInt64(facts.parity_tests);
    removed.append(json);
  }

  TransformStats total;
  walk::code(scope, [&](DexMethod*, IRCode& code) {
    auto stats = transform_method(code, values);
    total.reads_replaced += stats.reads_replaced;
    total.writes_removed += stats.writes_removed;
  });
  for (const auto& [field, value] : values) {
    type_class(field->get_class())->remove_field(field);
  }

  Json::Value kept(Json::arrayValue);
  for (const auto& [field, facts] : fields) {
    if (facts.dropped()) {
      Json::Value json;
      json["field"] = show(field);
      json["reason"] = facts.reason;
      kept.append(json);
    }
  }

  mgr.incr_metric("candidate_fields", fields.size());
  mgr.incr_metric("counter_fields_removed", values.size());
  mgr.incr_metric("parity_tests_resolved", parity_tests);
  mgr.incr_metric("reads_replaced", total.reads_replaced);
  mgr.incr_metric("writes_removed", total.writes_removed);
  TRACE(PM, 1,
        "[deoptfuscator] %zu counter fields, %zu parity tests, %zu reads "
        "replaced, %zu writes removed",
        values.size(), parity_tests, total.reads_replaced,
        total.writes_removed);

  if (!m_report.empty()) {
    Json::Value report;
    report["removed_fields"] = removed;
    report["kept_candidates"] = kept;
    report["parity_tests_resolved"] = Json::UInt64(parity_tests);
    report["reads_replaced"] = Json::UInt64(total.reads_replaced);
    report["writes_removed"] = Json::UInt64(total.writes_removed);
    std::ofstream out(conf.metafile(m_report));
    out << report;
  }
}

static DeoptfuscatorPass s_pass;
