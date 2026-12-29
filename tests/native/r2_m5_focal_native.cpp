#include <cassert>
#include <functional>
#include <future>
#include <thread>

#include "../../app/src/main/cpp/focal_native.cpp"

namespace {
constexpr char model[] = "test-facefinder";
constexpr int side = 25;
const std::vector<uint8_t> rgb(side * side * 3, 128);

void write_model(const char *path, float score = 1, uint32_t version = 3,
                 uint32_t bounds = 0x7f817f81, uint32_t depth = 1, uint32_t trees = 1) {
    std::ofstream file(path, std::ios::binary);
    const uint32_t header[] = {version, bounds, depth, trees};
    const int8_t codes[4] = {};
    const float values[] = {score, score, 0};
    file.write(reinterpret_cast<const char *>(header), sizeof(header));
    file.write(reinterpret_cast<const char *>(codes), sizeof(codes));
    file.write(reinterpret_cast<const char *>(values), sizeof(values));
    assert(file.good());
}

int probe(const char *path) {
    const uint8_t pixel[3] = {};
    float out[] = {-1, -1};
    const int status = openaver_focal_detect(pixel, 1, 1, 20, path, out);
    assert(out[0] == -1 && out[1] == -1);
    return status;
}

void check_abi(const char *bundled) {
    assert(probe(bundled) == 0);
    write_model(model);
    float out[] = {-1, -1};
    assert(openaver_focal_detect_timed(rgb.data(), side, side, 20, model, 0, out) == 1);
    // Two equally strong columns. Each has a mean row of 12.
    assert(std::abs(std::abs(out[0] - 0.48f) - 0.04f) < 1e-5f);
    assert(std::abs(out[1] - 0.48f) < 1e-5f);
    assert(openaver_focal_detect_timed_ratio(rgb.data(), side, side, 20, model, 0, 1.5f, out) == 1);
    assert(std::abs(out[0] - 0.48f) < 1e-5f);
    assert(std::abs(std::abs(out[1] - 0.48f) - 0.04f) < 1e-5f);
    assert(openaver_focal_detect(rgb.data(), 10001, side, 20, model, out) == -1);
}

void check_model() {
    assert(probe("missing-model") == -1);
    write_model(model, 1, 2);
    assert(probe(model) == -1);
    write_model(model, 1, 3, 0);
    assert(probe(model) == -1);
    write_model(model, 1, 3, 0x7f817f81, 0);
    assert(probe(model) == -1);
    write_model(model, 1, 3, 0x7f817f81, 1, 0);
    assert(probe(model) == -1);
    write_model(model, 1, 3, 0x7f817f81, 1, 2);  // Only one tree was written.
    assert(probe(model) == -1);
    write_model(model);
    assert(probe(model) == 0);
    write_model("different-model", -1);
    float out[2] = {};
    assert(openaver_focal_detect(rgb.data(), side, side, 20, "different-model", out) == 0);
    assert(openaver_focal_detect(rgb.data(), side, side, 20, model, out) == 1);
}

struct TestClock {
    using duration = std::chrono::milliseconds;
    using time_point = std::chrono::time_point<TestClock>;
    static inline std::function<time_point()> now;
};

void check_deadline() {
    int ticks = 0;
    TestClock::now = [&] { return TestClock::time_point(TestClock::duration(ticks++)); };
    write_model(model);
    float out[] = {-1, -1};
    // At width 25 only scale 20 runs. The scan visits rows 11 and 13.
    assert(detect_rgb<TestClock>(rgb.data(), side, side, 20, model, out, 3) == -2);
    assert(out[0] == -1 && out[1] == -1);
}

void check_concurrent_probe() {
    write_model(model);
    write_model("replacement", -1);
    std::promise<void> scanning, resume;
    auto resumed = resume.get_future();
    bool paused = false;
    TestClock::now = [&] {
        if (!paused) {
            paused = true;
            scanning.set_value();
            resumed.wait();
        }
        return TestClock::time_point{};
    };
    auto detection = std::async(std::launch::async, [&] {
        float out[2] = {};
        return detect_rgb<TestClock>(rgb.data(), side, side, 20, model, out, 0);
    });
    scanning.get_future().wait();
    auto health = std::async(std::launch::async, [] {
        return probe(model) == 0 && probe("replacement") == 0;
    });
    const auto status = health.wait_for(std::chrono::seconds(5));
    resume.set_value();
    assert(status == std::future_status::ready && health.get());
    assert(detection.get() == 1);  // The in-flight detection retained the original model.
}

_jbyteArray input;
_jfloatArray output;
_jobject context;
jsize input_length = 3, output_length = 2;
int copies = 0;

void check_jni() {
    JNINativeInterface_ ops{};
    ops.GetArrayLength = [](JNIEnv *, jarray array) -> jsize {
        return array == &input ? input_length : output_length;
    };
    ops.GetByteArrayRegion = [](JNIEnv *, jbyteArray, jsize, jsize, jbyte *) { ++copies; };
    ops.ExceptionCheck = [](JNIEnv *) -> jboolean { return JNI_FALSE; };
    ops.GetObjectClass = [](JNIEnv *, jobject) -> jclass { return nullptr; };
    JNIEnv env{&ops};
    auto detect = [&](int width, int min_face, jobject ctx) {
        return Java_dev_openaver_mobile_MainActivity_openaverFocalDetect(
            &env, nullptr, &input, width, 1, min_face, ctx, &output);
    };
    assert(detect(10001, 20, &context) == 0);
    assert(detect(1, 0, &context) == 0);
    assert(detect(1, 20, nullptr) == 0);
    input_length = 2;
    assert(detect(1, 20, &context) == 0);
    input_length = 3;
    output_length = 1;
    assert(detect(1, 20, &context) == 0);
    assert(copies == 0);
    output_length = 2;
    assert(detect(1, 20, &context) == 0);  // Failed context lookup after a valid copy.
    assert(copies == 1);
}
} // namespace

int main(int argc, char **argv) {
    assert(argc == 3);
    const std::string test = argv[1];
    if (test == "abi") check_abi(argv[2]);
    else if (test == "model") check_model();
    else if (test == "deadline") check_deadline();
    else if (test == "concurrent_probe") check_concurrent_probe();
    else if (test == "jni") check_jni();
    else if (test == "portraits") {
        // Isolated weak hits on texture are not a face. Overlapping scales
        // represent one sitter. An equally high face beside them is a group.
        std::vector<Face> hits{{30, 20, 35, 0.6f}, {145, 90, 26, 0.4f}};
        assert(portrait_count(hits) == 0);
        hits.push_back({38, 70, 48, 4.5f});
        hits.push_back({40, 70, 52, 5.2f});
        assert(portrait_count(hits) == 1);
        hits.push_back({39, 180, 49, 8.3f});
        assert(portrait_count(hits) == 2);
        std::vector<uint8_t> rgb(180 * 270 * 3, 60);
        assert(openaver_portrait_count(rgb.data(), 180, 270, argv[2]) == 0);
        assert(openaver_portrait_count(nullptr, 180, 270, argv[2]) < 0);
    }
    else return 2;
}
