# Counters like Square's, but a method handle names c: a field handle reads
# c without an sget, so removing c would break the handle. Deoptfuscator
# must keep c, d (whose values flow into c) and their predicate.
.class public final Lorg/deoptfuscator/fixture/Handles;
.super Ljava/lang/Object;

.field private static c:I
.field private static d:I

.method static constructor <clinit>()V
    .registers 1

    const/4 v0, 0x1
    sput v0, Lorg/deoptfuscator/fixture/Handles;->d:I
    return-void
.end method

.method private constructor <init>()V
    .registers 1

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    return-void
.end method

# A getter handle of c: const-method-handle, which the dex format allows
# from dex 039.
.method public static counter()Ljava/lang/invoke/MethodHandle;
    .registers 1

    const-method-handle v0, static-get@Lorg/deoptfuscator/fixture/Handles;->c:I
    return-object v0
.end method

.method public static twice(I)I
    .registers 3

    # d is odd, so d + 27 is even and the branch is never taken.
    sget v0, Lorg/deoptfuscator/fixture/Handles;->d:I
    add-int/lit8 v0, v0, 0x1b
    rem-int/lit16 v1, v0, 0x80
    sput v1, Lorg/deoptfuscator/fixture/Handles;->c:I
    rem-int/lit8 v0, v0, 0x2
    if-nez v0, :dead

    add-int v0, p0, p0
    return v0

    :dead
    return p0
.end method
