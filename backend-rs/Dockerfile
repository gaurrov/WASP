# syntax=docker/dockerfile:1
FROM rust:alpine AS builder
RUN apk add --no-cache musl-dev
WORKDIR /build

COPY Cargo.toml ./
RUN mkdir src && echo "fn main() {}" > src/main.rs && cargo build --release && rm -rf src

COPY src ./src
RUN touch src/main.rs && cargo test --release && cargo build --release

FROM alpine:3.21
RUN apk add --no-cache ca-certificates && adduser -D -H wasp
COPY --from=builder /build/target/release/wasp-gateway /usr/local/bin/wasp-gateway
USER wasp
EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/wasp-gateway"]
