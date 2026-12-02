# Optimize a reference *library* the way an app's ProGuard-family optimizer
# treats it when the library is linked into an app: keep only the public API,
# let private and package-private code be inlined, merged and removed.
# Used with: proguard @this-file -injars LIB.jar -outjars OUT.jar
#            -libraryjars android.jar
-keep public class * {
    public protected *;
}
-dontobfuscate
-dontpreverify
-allowaccessmodification
# The optimization filter of the Android SDK's proguard-android-optimize.txt
-optimizations !code/simplification/arithmetic,!code/simplification/cast,!field/*,!class/merging/*
-optimizationpasses 5
-dontwarn **
-dontnote **
