// Counter-based opaque predicates, the technique Deoptfuscator's pass
// removes from Android apps (README.md, "How it works"), as an LLVM 18 pass
// plugin, to measure deobfuscate-so --assume-private-data on a real
// library (experiments/native_bcf/README.md, "Counters").
//
// The module gets four private counters with a known parity:
//
//   ctr.0 = 0 (even)  ctr.1 = 1 (odd)  ctr.2 = 2 (even)  ctr.3 = 3 (odd)
//
// and every block of every function defined in it (after its phis, and in
// the entry block after its allocas) starts with one update of the
// counters that keeps those parities and a branch on a parity. The side
// the branch never takes is a junk block that stores into ctr_sink
// (volatile, so the optimizer keeps it) and goes on to the block. Updates
// (one per block, chosen by a generator seeded by the function's name):
//
//   step: t = ctr.0 + 15; ctr.1 = t % 128; branch on t % 2 != 0;
//         ctr.0 = (ctr.1 + ctr.2) * 2
//   half: ctr.2 = ctr.2 + ctr.1 + 1; branch on ctr.2 % 2 == 0 (or on
//         ctr.1 % 2 == 0, which never holds)
//   mix:  ctr.3 = ctr.1 ^ ctr.2; branch on ctr.3 % 2 != 0
//
// The program never reads the counters, so a conditional branch that
// depends on one was made here: groundtruth.py --globals '^ctr\.[0-3]$'.
//
// Build (Ubuntu 24.04, llvm-18-dev):
//   clang++-18 -shared -fPIC $(llvm-config-18 --cxxflags) \
//       CounterBCF.cpp -o CounterBCF.so
// Use: clang-18 ... -fpass-plugin=CounterBCF.so

#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/PassManager.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Passes/PassPlugin.h"

#include <cstdint>
#include <vector>

using namespace llvm;

namespace {

// splitmix64, seeded by the function's name (FNV-1a): the same build
// every time.
struct Rng {
  uint64_t s;
  explicit Rng(StringRef name) : s(1469598103934665603ULL) {
    for (unsigned char c : name)
      s = (s ^ c) * 1099511628211ULL;
  }
  uint64_t next() {
    uint64_t z = (s += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
  }
};

struct CounterBCF : PassInfoMixin<CounterBCF> {
  PreservedAnalyses run(Module &M, ModuleAnalysisManager &) {
    LLVMContext &C = M.getContext();
    Type *I32 = Type::getInt32Ty(C);
    auto global = [&](const char *name, int value) {
      auto *g = new GlobalVariable(M, I32, false, GlobalValue::InternalLinkage,
                                   ConstantInt::get(I32, value), name);
      g->setAlignment(Align(4));
      return g;
    };
    std::vector<Function *> funcs;
    for (Function &F : M)
      if (!F.isDeclaration())
        funcs.push_back(&F);
    if (funcs.empty())
      return PreservedAnalyses::all();
    GlobalVariable *ctr[4] = {global("ctr.0", 0), global("ctr.1", 1),
                              global("ctr.2", 2), global("ctr.3", 3)};
    GlobalVariable *sink = global("ctr_sink", 0);
    unsigned n = 0;
    for (Function *F : funcs) {
      Rng rng(F->getName());
      std::vector<BasicBlock *> blocks;
      for (BasicBlock &BB : *F)
        if (!BB.isEHPad() && !BB.isLandingPad())
          blocks.push_back(&BB);
      for (BasicBlock *BB : blocks) {
        Instruction *at = &*BB->getFirstInsertionPt();
        if (BB->isEntryBlock())
          while (isa<AllocaInst>(at) || isa<DbgInfoIntrinsic>(at))
            at = at->getNextNode();
        if (!at || at->isEHPad())
          continue;
        BasicBlock *body = BB->splitBasicBlock(at, BB->getName() + ".ctr");
        BB->getTerminator()->eraseFromParent();
        BasicBlock *junk =
            BasicBlock::Create(C, BB->getName() + ".junk", F, body);
        IRBuilder<> b(BB);
        auto load = [&](int i) {
          return b.CreateAlignedLoad(I32, ctr[i], Align(4));
        };
        auto store = [&](Value *v, int i) {
          b.CreateAlignedStore(v, ctr[i], Align(4));
        };
        auto two = ConstantInt::get(I32, 2);
        auto zero = ConstantInt::get(I32, 0);
        Value *cond;     // holds on every execution...
        bool taken;      // ...if taken, else never holds
        Value *junkval;
        switch (rng.next() % 3) {
        case 0: {  // step
          Value *t = b.CreateAdd(load(0), ConstantInt::get(I32, 15));
          store(b.CreateSRem(t, ConstantInt::get(I32, 128)), 1);
          cond = b.CreateICmpNE(b.CreateSRem(t, two), zero);
          taken = true;
          store(b.CreateMul(b.CreateAdd(load(1), load(2)), two), 0);
          junkval = t;
          break;
        }
        case 1: {  // half
          Value *c1 = load(1);
          Value *c2 = b.CreateAdd(b.CreateAdd(load(2), c1),
                                  ConstantInt::get(I32, 1));
          store(c2, 2);
          taken = rng.next() % 2;
          cond = b.CreateICmpEQ(b.CreateSRem(taken ? c2 : c1, two), zero);
          junkval = c2;
          break;
        }
        default: {  // mix
          Value *c3 = b.CreateXor(load(1), load(2));
          store(c3, 3);
          cond = b.CreateICmpNE(b.CreateSRem(c3, two), zero);
          taken = true;
          junkval = c3;
          break;
        }
        }
        if (taken)
          b.CreateCondBr(cond, body, junk);
        else
          b.CreateCondBr(cond, junk, body);
        IRBuilder<> j(junk);
        j.CreateAlignedStore(j.CreateXor(junkval, ConstantInt::get(I32, 0x5a5a)),
                             sink, Align(4), /*isVolatile=*/true);
        j.CreateBr(body);
        n++;
      }
    }
    errs() << "CounterBCF: " << n << " predicates in " << funcs.size()
           << " functions of " << M.getName() << "\n";
    return PreservedAnalyses::none();
  }
};

} // namespace

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
  return {LLVM_PLUGIN_API_VERSION, "CounterBCF", "1.0", [](PassBuilder &PB) {
            PB.registerPipelineStartEPCallback(
                [](ModulePassManager &MPM, OptimizationLevel) {
                  MPM.addPass(CounterBCF());
                });
          }};
}
