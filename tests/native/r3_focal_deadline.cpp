#include <cassert>

#include "../../app/src/main/cpp/focal_native.cpp"

namespace {
constexpr int width = 25;
constexpr int min_face = 20;
constexpr int timeout_ms = 5000;
constexpr char model_path[] = "deadline-test-facefinder";

// One depth-one tree that accepts or rejects every scan window uniformly.
void write_model(float score) {
    std::ofstream file(model_path, std::ios::binary);
    const uint32_t header[] = {3, 0x7f817f81, 1, 1};
    const int8_t codes[4] = {};
    const float values[] = {score, score, 0};
    file.write(reinterpret_cast<const char *>(header), sizeof(header));
    file.write(reinterpret_cast<const char *>(codes), sizeof(codes));
    file.write(reinterpret_cast<const char *>(values), sizeof(values));
    assert(file.good());
}

struct TestClock {
    using duration = std::chrono::milliseconds;
    using time_point = std::chrono::time_point<TestClock>;
    static inline int reads = 0;
    static inline int expires_on_read = 0;

    static time_point now() {
        ++reads;
        if (reads == 1) return time_point{};
        return time_point(duration(reads < expires_on_read ? timeout_ms - 1 : timeout_ms));
    }
};

void expect_timeout(int height, int expires_on_read) {
    const std::vector<uint8_t> rgb(width * height * 3, 128);
    float out[] = {-1, -1};
    TestClock::reads = 0;
    TestClock::expires_on_read = expires_on_read;
    assert(detect_rgb<TestClock>(rgb.data(), width, height, min_face,
                                 model_path, out, timeout_ms) == -2);
    assert(out[0] == -1 && out[1] == -1);
}

void check_no_face_after_scan() {
    write_model(-1);
    // Reads 1–4 start the budget, enter scale 20, and enter rows 11 and 13.
    expect_timeout(width, 5);
}

void check_cluster_comparisons() {
    write_model(1);
    // The 490 scan rows produce 980 detections. Reach read 2000 only by
    // checking repeatedly within the pair comparisons.
    expect_timeout(1000, 2000);
}

void check_before_publishing_coordinates() {
    write_model(1);
    // Four faces finish clustering within one polling interval. Expire at
    // the first read following the check immediately after the scan.
    expect_timeout(width, 6);
}
} // namespace

int main(int argc, char **argv) {
    assert(argc == 2);
    const std::string test = argv[1];
    if (test == "no_face_after_scan") check_no_face_after_scan();
    else if (test == "cluster_comparisons") check_cluster_comparisons();
    else if (test == "before_publishing_coordinates") check_before_publishing_coordinates();
    else return 2;
}
