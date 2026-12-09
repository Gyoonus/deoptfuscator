# A call site (invoke-custom) and a call of a method handle
# (invoke-polymorphic), which the dex format allows from dex 038, and a
# method type constant (const-method-type), allowed from dex 039. No counter
# is involved.
.class public final Lorg/deoptfuscator/fixture/Sites;
.super Ljava/lang/Object;

.method private constructor <init>()V
    .registers 1

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    return-void
.end method

# The bootstrap method: binds the call site to the static method of this
# class that it names. The extra argument is unused.
.method public static boot(Ljava/lang/invoke/MethodHandles$Lookup;Ljava/lang/String;Ljava/lang/invoke/MethodType;I)Ljava/lang/invoke/CallSite;
    .registers 6

    const-class v0, Lorg/deoptfuscator/fixture/Sites;
    invoke-virtual {p0, v0, p1, p2}, Ljava/lang/invoke/MethodHandles$Lookup;->findStatic(Ljava/lang/Class;Ljava/lang/String;Ljava/lang/invoke/MethodType;)Ljava/lang/invoke/MethodHandle;
    move-result-object v0
    new-instance v1, Ljava/lang/invoke/ConstantCallSite;
    invoke-direct {v1, v0}, Ljava/lang/invoke/ConstantCallSite;-><init>(Ljava/lang/invoke/MethodHandle;)V
    return-object v1
.end method

.method public static square(I)I
    .registers 2

    mul-int v0, p0, p0
    return v0
.end method

.method public static run(I)I
    .registers 2

    invoke-custom {p0}, call_site_0("square", (I)I, 7)@Lorg/deoptfuscator/fixture/Sites;->boot(Ljava/lang/invoke/MethodHandles$Lookup;Ljava/lang/String;Ljava/lang/invoke/MethodType;I)Ljava/lang/invoke/CallSite;
    move-result v0
    return v0
.end method

.method public static call(Ljava/lang/invoke/MethodHandle;I)I
    .registers 3

    invoke-polymorphic {p0, p1}, Ljava/lang/invoke/MethodHandle;->invokeExact([Ljava/lang/Object;)Ljava/lang/Object;, (I)I
    move-result v0
    return v0
.end method

.method public static type()Ljava/lang/invoke/MethodType;
    .registers 1

    const-method-type v0, (I)I
    return-object v0
.end method
