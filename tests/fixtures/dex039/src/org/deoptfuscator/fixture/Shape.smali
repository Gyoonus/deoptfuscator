# A shape. describe() is a default method: an interface method with code,
# which the dex format allows from dex 037.
.class public interface abstract Lorg/deoptfuscator/fixture/Shape;
.super Ljava/lang/Object;

.method public abstract area()I
.end method

.method public describe()Ljava/lang/String;
    .registers 2

    const-string v0, "a shape"
    return-object v0
.end method
