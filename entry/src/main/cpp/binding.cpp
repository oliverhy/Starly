// The very same Node-API adapter is exercised as a host .node module.
#ifdef STARLY_HOST_TEST
#include <node_api.h>
#else
#include <napi/native_api.h>
#endif
#include <cstdint>
#include <memory>
#include <new>

extern "C" {
struct Core;
Core* starly_new();
void starly_delete(Core*);
const uint8_t* starly_call(Core*, const char*, size_t, const char*, size_t, size_t*);
}

namespace {
napi_value Fail(napi_env env) {
    napi_throw_error(env, nullptr, "Starly transcript operation rejected");
    return nullptr;
}

napi_value Call(napi_env env, napi_callback_info info) {
    size_t count = 2;
    napi_value argv[2]{};
    void* data = nullptr;
    if (napi_get_cb_info(env, info, &count, argv, nullptr, &data) != napi_ok || count != 2 || !data)
        return Fail(env);
    char name[48];
    size_t opLen = 0, len = 0;
    if (napi_get_value_string_utf8(env, argv[0], name, sizeof(name), &opLen) != napi_ok ||
        opLen >= sizeof(name) - 1 ||
        napi_get_value_string_utf8(env, argv[1], nullptr, 0, &len) != napi_ok || len > 32 * 1024 * 1024)
        return Fail(env);
    std::unique_ptr<char[]> bytes(new(std::nothrow) char[len + 1]);
    size_t read = 0;
    if (!bytes || napi_get_value_string_utf8(env, argv[1], bytes.get(), len + 1, &read) != napi_ok || read != len)
        return Fail(env);
    size_t size = 0;
    // The result is owned by the closure and valid until its next call.
    const auto* result = starly_call(static_cast<Core*>(data), name, opLen, bytes.get(), len, &size);
    napi_value value;
    if (!result || napi_create_string_utf8(env, reinterpret_cast<const char*>(result), size, &value) != napi_ok)
        return Fail(env);
    return value;
}

void Dispose(napi_env, void* data, void*) { starly_delete(static_cast<Core*>(data)); }

napi_value Create(napi_env env, napi_callback_info) {
    auto* core = starly_new();
    napi_value fn;
    if (!core || napi_create_function(env, "starly", NAPI_AUTO_LENGTH, Call, core, &fn) != napi_ok ||
        napi_add_finalizer(env, fn, core, Dispose, nullptr, nullptr) != napi_ok) {
        starly_delete(core);
        return Fail(env);
    }
    return fn;
}

napi_value Init(napi_env env, napi_value exports) {
    napi_property_descriptor desc = {"create", nullptr, Create, nullptr, nullptr, nullptr, napi_default, nullptr};
    return napi_define_properties(env, exports, 1, &desc) == napi_ok ? exports : Fail(env);
}
} // namespace

#ifdef STARLY_HOST_TEST
NAPI_MODULE(starly_core, Init)
#else
static napi_module module = {1, 0, nullptr, Init, "starly_core", nullptr, {nullptr}};
extern "C" __attribute__((constructor)) void RegisterStarlyCore() {
    napi_module_register(&module);
}
#endif
