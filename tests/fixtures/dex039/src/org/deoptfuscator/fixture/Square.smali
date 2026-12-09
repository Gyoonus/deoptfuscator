# A square, with the counter-based opaque predicates that the obfuscation
# inserts: the counters a (even) and b (odd) keep their parity, so each
# parity test always takes the same side. Deoptfuscator removes both
# counters and both predicates.
.class public Lorg/deoptfuscator/fixture/Square;
.super Ljava/lang/Object;
.implements Lorg/deoptfuscator/fixture/Shape;

.field private static a:I
.field private static b:I
.field private final side:I

.method static constructor <clinit>()V
    .registers 1

    const/4 v0, 0x0
    sput v0, Lorg/deoptfuscator/fixture/Square;->a:I
    const/4 v0, 0x1
    sput v0, Lorg/deoptfuscator/fixture/Square;->b:I
    return-void
.end method

.method public constructor <init>(I)V
    .registers 2

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    iput p1, p0, Lorg/deoptfuscator/fixture/Square;->side:I
    return-void
.end method

.method public area()I
    .registers 4

    # b is odd, so b + 9 is even and the branch is never taken.
    sget v0, Lorg/deoptfuscator/fixture/Square;->b:I
    add-int/lit8 v0, v0, 0x9
    rem-int/lit16 v1, v0, 0x80
    sput v1, Lorg/deoptfuscator/fixture/Square;->a:I
    rem-int/lit8 v0, v0, 0x2
    if-nez v0, :dead

    iget v2, p0, Lorg/deoptfuscator/fixture/Square;->side:I
    mul-int v0, v2, v2
    return v0

    :dead
    const/4 v0, -0x1
    return v0
.end method

.method public describe()Ljava/lang/String;
    .registers 3

    # a is even, so a + 61 is odd and the branch is never taken.
    sget v0, Lorg/deoptfuscator/fixture/Square;->a:I
    add-int/lit8 v0, v0, 0x3d
    rem-int/lit16 v1, v0, 0x80
    sput v1, Lorg/deoptfuscator/fixture/Square;->b:I
    rem-int/lit8 v0, v0, 0x2
    if-eqz v0, :dead

    # Shape.super.describe(): an invoke-super of an interface method, which
    # the dex format allows from dex 037.
    invoke-super {p0}, Lorg/deoptfuscator/fixture/Shape;->describe()Ljava/lang/String;
    move-result-object v0
    return-object v0

    :dead
    const/4 v0, 0x0
    return-object v0
.end method
