FROM postgres:17.7-alpine AS build
ADD https://github.com/pgvector/pgvector/archive/refs/tags/v0.8.2.tar.gz /tmp/pgvector.tar.gz
RUN apk add --no-cache build-base clang llvm-dev \
    && tar -xzf /tmp/pgvector.tar.gz -C /tmp \
    && make -C /tmp/pgvector-0.8.2 OPTFLAGS='' with_llvm=no \
    && make -C /tmp/pgvector-0.8.2 with_llvm=no DESTDIR=/vector install

FROM postgres:17.7-alpine
COPY --from=build /vector/ /
