cmake_minimum_required(VERSION 3.16)
project(starly_core LANGUAGES CXX)

if(OHOS_ARCH STREQUAL "arm64-v8a")
  set(TRIPLE aarch64-unknown-linux-ohos)
elseif(OHOS_ARCH STREQUAL "x86_64")
  set(TRIPLE x86_64-unknown-linux-ohos)
else()
  message(FATAL_ERROR "Unsupported Starly ABI: ${OHOS_ARCH}")
endif()

find_program(CARGO cargo HINTS "$ENV{CARGO_HOME}/bin" "$ENV{USERPROFILE}/.cargo/bin" "$ENV{HOME}/.cargo/bin" NO_CMAKE_FIND_ROOT_PATH REQUIRED)
get_filename_component(RUST_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../rust" ABSOLUTE)
set(RUST_ARCHIVE "${RUST_DIR}/target/${TRIPLE}/release/libstarly_mobile_core.a")
file(GLOB_RECURSE SOURCES CONFIGURE_DEPENDS "${RUST_DIR}/src/*.rs")
add_custom_command(OUTPUT "${RUST_ARCHIVE}"
    COMMAND "${CARGO}" build --release --locked --target ${TRIPLE} --target-dir "${RUST_DIR}/target"
    WORKING_DIRECTORY "${RUST_DIR}"
    DEPENDS ${SOURCES} "${RUST_DIR}/Cargo.toml" "${RUST_DIR}/Cargo.lock"
    VERBATIM)
add_custom_target(starly_rust DEPENDS "${RUST_ARCHIVE}")
add_library(starly_core SHARED binding.cpp)
add_dependencies(starly_core starly_rust)
target_compile_features(starly_core PRIVATE cxx_std_17)
target_link_options(starly_core PRIVATE "-Wl,--exclude-libs,ALL" "-Wl,--gc-sections")
target_link_libraries(starly_core PRIVATE "${RUST_ARCHIVE}" libace_napi.z.so)
