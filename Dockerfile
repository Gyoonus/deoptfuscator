# Deoptfuscator v2 image: redex-all with the DeoptfuscatorPass, plus the
# Python driver, zipalign and apksigner.
#
#   docker build -t deoptfuscator .
#   docker run --rm -v "$PWD:/work" deoptfuscator app.apk

ARG UBUNTU=24.04

FROM ubuntu:${UBUNTU} AS build
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates git cmake ninja-build g++ make python3 \
      binutils-dev libiberty-dev libjemalloc-dev libjsoncpp-dev liblz4-dev \
      liblzma-dev zlib1g-dev libprotobuf-dev protobuf-compiler \
      libboost-filesystem-dev libboost-iostreams-dev \
      libboost-program-options-dev libboost-regex-dev libboost-system-dev \
      libboost-thread-dev \
    && rm -rf /var/lib/apt/lists/*

# Build Redex itself first, so that changing the pass does not invalidate
# this (slow) layer. Redex adds every opt/* directory to the include path, so
# opt/deoptfuscator must exist from the start; otherwise adding it later would
# change every compile command and rebuild everything.
COPY REDEX_COMMIT /src/
RUN mkdir -p /src/redex && cd /src/redex \
    && git init -q \
    && git fetch -q --depth 1 https://github.com/facebook/redex.git \
         "$(tr -d '[:space:]' < /src/REDEX_COMMIT)" \
    && git checkout -q FETCH_HEAD \
    && mkdir -p opt/deoptfuscator \
    && cmake -S /src/redex -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /build --target redex-all

COPY redex-pass/ /src/redex/opt/deoptfuscator/
RUN cmake -S /src/redex -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /build --target redex-all \
    && strip /build/redex-all

FROM ubuntu:${UBUNTU}
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 zipalign apksigner dexdump \
      libboost-filesystem1.83.0 libboost-iostreams1.83.0 \
      libboost-program-options1.83.0 libboost-thread1.83.0 \
      libjsoncpp25 zlib1g \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /build/redex-all /usr/local/bin/redex-all
COPY deoptfuscator.py deoptfuscator.keystore LICENSE README.md /opt/deoptfuscator/
COPY config/ /opt/deoptfuscator/config/
COPY tests/ /opt/deoptfuscator/tests/
RUN redex-all --help > /dev/null
WORKDIR /work
ENTRYPOINT ["python3", "/opt/deoptfuscator/deoptfuscator.py"]
