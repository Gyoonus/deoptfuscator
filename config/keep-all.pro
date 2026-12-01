# Keep every class and member: Deoptfuscator only rewrites method bodies, so
# nothing may be removed or renamed on the assumption that it is unused.
# (DeoptfuscatorPass still removes the counter fields it rewrote.)
-keep class ** { *; }
-dontobfuscate
