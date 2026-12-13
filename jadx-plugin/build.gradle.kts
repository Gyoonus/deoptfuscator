// The jadx plugin: runs the deoptfuscator command on each APK before jadx
// loads it. Build with Gradle 8 (no wrapper is committed):
//   gradle -p jadx-plugin build    ->  jadx-plugin/build/libs/jadx-deoptfuscator-<version>.jar
plugins {
    `java-library`
}

// One version for the whole project: the Python package's.
val deoptVersion: String = Regex("""__version__\s*=\s*"([^"]+)"""")
    .find(file("../src/deopt/__init__.py").readText())
    ?.groupValues?.get(1)
    ?: error("no __version__ in src/deopt/__init__.py")
version = deoptVersion

base {
    archivesName.set("jadx-deoptfuscator")
}

repositories {
    mavenCentral()
}

// The oldest jadx with every plugin API used here (JadxPluginContext.files()).
val jadxVersion = "1.5.1"

dependencies {
    // jadx provides these at run time. gson and slf4j are jadx-core's own
    // dependencies, at the versions jadx 1.5.1 uses.
    compileOnly("io.github.skylot:jadx-core:$jadxVersion")
    compileOnly("com.google.code.gson:gson:2.11.0")
    compileOnly("org.slf4j:slf4j-api:2.0.16")

    testImplementation("io.github.skylot:jadx-core:$jadxVersion")
    testImplementation("io.github.skylot:jadx-dex-input:$jadxVersion") {
        // Only for showing smali, which the tests do not do; it is on Google's
        // Maven repository, not Maven Central.
        exclude(group = "com.android.tools.smali")
    }
    testImplementation("org.junit.jupiter:junit-jupiter:5.12.1")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

tasks.withType<JavaCompile>().configureEach {
    options.release.set(11)
    options.encoding = "UTF-8"
}

tasks.test {
    useJUnitPlatform()
    systemProperty("deopt.fixture", file("../tests/fixtures/2buntu/obfuscated.apk").absolutePath)
    testLogging {
        events("passed", "skipped", "failed")
        exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL
    }
}
