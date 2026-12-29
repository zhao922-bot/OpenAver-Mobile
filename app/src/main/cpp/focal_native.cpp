#include <android/log.h>
#include <chrono>
#include <jni.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <limits>
#include <memory>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

#define LOG_TAG "OpenAverFocal"
#define ALOGW(...) __android_log_print(ANDROID_LOG_WARN, LOG_TAG, __VA_ARGS__)

namespace {

struct Face { int row; int col; int scale; float q; };

struct Cascade {
    std::vector<int8_t> codes;
    std::vector<float> preds;
    std::vector<float> thresholds;
    int depth = 0;
    int trees = 0;
};

const int32_t QCOS[] = {
    256, 251, 236, 212, 181, 142, 97, 49, 0, -49, -97, -142, -181, -212, -236, -251,
    -256, -251, -236, -212, -181, -142, -97, -49, 0, 49, 97, 142, 181, 212, 236, 251
};
const int32_t QSIN[] = {
    0, 49, 97, 142, 181, 212, 236, 251, 256, 251, 236, 212, 181, 142, 97, 49,
    0, -49, -97, -142, -181, -212, -236, -251, -256, -251, -236, -212, -181, -142, -97, -49
};

bool read_u32(std::ifstream &in, uint32_t &out) {
    in.read(reinterpret_cast<char*>(&out), sizeof(out));
    return in.good();
}


float classify_region(const Cascade &c, int r0, int col0, int scale,
                      const std::vector<uint8_t> &pixels, int dim) {
    int r = r0 << 8;
    int col = col0 << 8;
    float out = 0.0f;
    int root = 0;
    for (int i = 0; i < c.trees; ++i) {
        int idx = 1;
        for (int d = 0; d < c.depth; ++d) {
            int b = root + 4 * idx;
            int x1 = (((r + c.codes[b] * scale) >> 8) * dim) +
                     ((col + c.codes[b + 1] * scale) >> 8);
            int x2 = (((r + c.codes[b + 2] * scale) >> 8) * dim) +
                     ((col + c.codes[b + 3] * scale) >> 8);
            idx = (idx << 1) + (pixels[x1] <= pixels[x2] ? 1 : 0);
        }
        out += c.preds[(1 << c.depth) * i + idx - (1 << c.depth)];
        if (out <= c.thresholds[i]) return -1.0f;
        root += 4 * (1 << c.depth);
    }
    return out - c.thresholds[c.trees - 1];
}

template <typename Clock>
std::vector<Face> run_cascade(const Cascade &c, const std::vector<uint8_t> &pixels,
                              int rows, int cols, int min_size, int max_size,
                              const std::chrono::time_point<Clock> &deadline,
                              bool &timed_out) {
    std::vector<Face> dets;
    const float shift = 0.10f;
    const float scale_factor = 1.08f;
    int scale = min_size;
    while (scale <= max_size) {
        if (Clock::now() >= deadline) {
            timed_out = true;
            return {};
        }
        int step = static_cast<int>(shift * scale);
        if (step < 1) step = 1;
        int offset = scale / 2 + 1;
        for (int row = offset; row <= rows - offset; row += step) {
            if (Clock::now() >= deadline) {
                timed_out = true;
                return {};
            }
            for (int col = offset; col <= cols - offset; col += step) {
                float q = classify_region(c, row, col, scale, pixels, cols);
                if (q > 0.0f) dets.push_back({row, col, scale, q});
            }
        }
        int grow = static_cast<int>(scale * scale_factor - scale);
        scale += grow > 2 ? grow : 2;
    }
    return dets;
}

template <typename Clock>
bool deadline_reached(const std::chrono::time_point<Clock> &deadline) {
    return deadline != std::chrono::time_point<Clock>::max() && Clock::now() >= deadline;
}

struct Cluster { float x; float y; float weight; };

template <typename Clock>
std::vector<Cluster> strongest_cluster(const std::vector<Face> &faces,
                                       int width, int height, int axis,
                                       const std::chrono::time_point<Clock> &deadline,
                                       bool &timed_out) {
    constexpr int deadline_check_interval = 256;
    const bool has_deadline = deadline != std::chrono::time_point<Clock>::max();
    int work_until_check = deadline_check_interval;
    // Count work across rows of the pair loop as well as the linear passes.
    const auto poll_deadline = [&] {
        if (!has_deadline || --work_until_check != 0) return false;
        work_until_check = deadline_check_interval;
        if (Clock::now() < deadline) return false;
        timed_out = true;
        return true;
    };

    const int n = static_cast<int>(faces.size());
    std::vector<int> parent;
    parent.reserve(faces.size());
    for (int i = 0; i < n; ++i) {
        if (poll_deadline()) return {};
        parent.push_back(i);
    }
    auto find = [&](int x) {
        while (parent[x] != x) {
            parent[x] = parent[parent[x]];
            x = parent[x];
        }
        return x;
    };
    for (int i = 0; i < n; ++i) {
        for (int j = i + 1; j < n; ++j) {
            if (poll_deadline()) return {};
            float pi = axis == 0 ? float(faces[i].col) / width : float(faces[i].row) / height;
            float pj = axis == 0 ? float(faces[j].col) / width : float(faces[j].row) / height;
            if (std::fabs(pi - pj) <= 0.05f) {
                int a = find(i), b = find(j);
                if (a != b) parent[b] = a;
            }
        }
    }
    std::vector<Cluster> groups;
    std::vector<int> roots;
    for (int i = 0; i < n; ++i) {
        if (poll_deadline()) return {};
        int root = find(i);
        auto it = std::find(roots.begin(), roots.end(), root);
        if (it == roots.end()) {
            roots.push_back(root);
            groups.push_back({0.0f, 0.0f, 0.0f});
        }
        Cluster &g = groups[std::find(roots.begin(), roots.end(), root) - roots.begin()];
        float w = float(faces[i].scale) * faces[i].q;
        g.x += (float(faces[i].col) / width) * w;
        g.y += (float(faces[i].row) / height) * w;
        g.weight += w;
    }
    std::sort(groups.begin(), groups.end(), [](const Cluster &a, const Cluster &b) {
        return a.weight > b.weight;
    });
    if (!groups.empty() && groups.front().weight > 0.0f) {
        groups.front().x /= groups.front().weight;
        groups.front().y /= groups.front().weight;
    }
    return groups;
}

void rgb_to_gray(const uint8_t *rgb, int count, std::vector<uint8_t> &gray) {
    gray.resize(count);
    const float k = 257.0f / 256.0f;
    for (int i = 0, o = 0; i < count; ++i, o += 3) {
        gray[i] = static_cast<uint8_t>((0.299f * rgb[o] + 0.587f * rgb[o + 1] +
                                        0.114f * rgb[o + 2]) * k);
    }
}

bool unpack_cascade(Cascade &c, const std::string &path) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    const std::streamoff file_size = in.tellg();
    // Bound both the model allocation and the classifier's integer offsets.
    if (file_size < 16 || file_size > 64 * 1024 * 1024) return false;
    in.seekg(0);
    uint32_t version, bounds, depth, trees;
    if (!read_u32(in, version) || !read_u32(in, bounds) ||
        !read_u32(in, depth) || !read_u32(in, trees)) return false;
    // This classifier implements the bundled v3 facefinder's sampling window.
    if (version != 3 || bounds != 0x7f817f81u ||
        depth == 0 || depth >= 31 || trees == 0) return false;
    const int n_leaf = 1 << depth;
    const uint64_t bytes_per_tree = uint64_t(n_leaf) * 8;
    const uint64_t payload = static_cast<uint64_t>(file_size - 16);
    if (payload / trees != bytes_per_tree || payload % trees != 0) return false;
    const int n_code = 4 * n_leaf - 4;
    c.depth = static_cast<int>(depth);
    c.trees = static_cast<int>(trees);
    c.codes.reserve((4 + n_code) * trees);
    c.preds.reserve(n_leaf * trees);
    c.thresholds.reserve(trees);
    for (uint32_t t = 0; t < trees; ++t) {
        int8_t zeros[4] = {0, 0, 0, 0};
        c.codes.insert(c.codes.end(), zeros, zeros + 4);
        std::vector<int8_t> code(n_code);
        in.read(reinterpret_cast<char*>(code.data()), n_code);
        if (!in) return false;
        c.codes.insert(c.codes.end(), code.begin(), code.end());
        std::vector<float> pred(n_leaf);
        in.read(reinterpret_cast<char*>(pred.data()), sizeof(float) * n_leaf);
        if (!in) return false;
        c.preds.insert(c.preds.end(), pred.begin(), pred.end());
        float threshold = 0.0f;
        in.read(reinterpret_cast<char*>(&threshold), sizeof(threshold));
        if (!in) return false;
        c.thresholds.push_back(threshold);
    }
    return true;
}

std::string cascade_path(JNIEnv *env, jobject context) {
    jclass cls = env->GetObjectClass(context);
    if (!cls) return {};
    jmethodID get_files = env->GetMethodID(cls, "getFilesDir", "()Ljava/io/File;");
    if (!get_files) return {};
    jobject file = env->CallObjectMethod(context, get_files);
    if (env->ExceptionCheck() || !file) return {};
    jclass file_cls = env->GetObjectClass(file);
    if (!file_cls) return {};
    jmethodID get_abs = env->GetMethodID(file_cls, "getAbsolutePath", "()Ljava/lang/String;");
    if (!get_abs) return {};
    jstring jpath = static_cast<jstring>(env->CallObjectMethod(file, get_abs));
    if (env->ExceptionCheck() || !jpath) return {};
    const auto release = [&](const char *s) { env->ReleaseStringUTFChars(jpath, s); };
    std::unique_ptr<const char, decltype(release)> chars(env->GetStringUTFChars(jpath, nullptr), release);
    if (!chars || !*chars) return {};
    return std::string(chars.get()) + "/chaquopy/AssetFinder/app/core/focal/facefinder";
}

std::mutex g_cascade_mutex;
std::shared_ptr<const Cascade> g_cascade;
std::string g_cascade_path;

std::shared_ptr<const Cascade> load_cascade(const char *path) {
    std::lock_guard<std::mutex> lock(g_cascade_mutex);
    if (!g_cascade || g_cascade_path != path) {
        auto model = std::make_shared<Cascade>();
        if (!unpack_cascade(*model, path)) {
            ALOGW("unable to unpack facefinder: %s", path);
            return {};
        }
        g_cascade_path = path;
        g_cascade = std::move(model);
    }
    return g_cascade;
}

bool valid_dimensions(int width, int height) {
    return width > 0 && width <= 10000 && height > 0 && height <= 10000;
}

// The focal detector groups hits along the crop axis. A portrait filter
// needs separate clusters for two faces on the same row, so use both axes.
int portrait_count(std::vector<Face> hits) {
    if (hits.size() > 4096) return -1;
    std::sort(hits.begin(), hits.end(), [](const Face &a, const Face &b) {
        return a.q > b.q;
    });
    int count = 0;
    for (size_t i = 0; i < hits.size(); ++i) {
        const auto &anchor = hits[i];
        if (anchor.q < 1.0f) continue;
        float score = anchor.q;
        for (size_t j = i + 1; j < hits.size(); ++j) {
            auto &other = hits[j];
            if (other.q <= 0) continue;
            const float gap = 0.45f * std::max(anchor.scale, other.scale);
            if (std::abs(other.row - anchor.row) < gap &&
                std::abs(other.col - anchor.col) < gap) {
                score += other.q;
                other.q = 0;
            }
        }
        if (score >= 6.0f && ++count == 2) break;
    }
    return count;
}

template <typename Clock = std::chrono::steady_clock>
int detect_rgb(const uint8_t *rgb, int width, int height, int min_face,
               const char *cascade_path_utf8, float *out, int timeout_ms,
               float ratio = 0.71f, bool portrait = false) {
    if (rgb == nullptr || (!portrait && out == nullptr) || !valid_dimensions(width, height) ||
        min_face <= 0 ||
        cascade_path_utf8 == nullptr || cascade_path_utf8[0] == '\0') {
        return -1;
    }

    try {
        const auto cascade = load_cascade(cascade_path_utf8);
        if (!cascade) return -1;

        const int count = width * height;
        std::vector<uint8_t> gray(count);
        rgb_to_gray(rgb, count, gray);

        const auto deadline = timeout_ms > 0
            ? Clock::now() +
                  std::chrono::milliseconds(timeout_ms)
            : Clock::time_point::max();
        bool timed_out = false;
        const int max_face = static_cast<int>(float(width) * 0.8f);
        std::vector<Face> faces = run_cascade(
            *cascade, gray, height, width, min_face, max_face,
            deadline, timed_out
        );
        if (timed_out || deadline_reached(deadline)) {
            return -2;
        }
        if (faces.empty()) {
            return 0;
        }
        if (portrait) return portrait_count(std::move(faces));

        const float effective_ratio =
            (std::isfinite(ratio) && ratio > 0.0f) ? ratio : 0.71f;
        const int axis =
            (static_cast<float>(height) * effective_ratio < width)
                ? 0
                : 1;
        const std::vector<Cluster> clusters =
            strongest_cluster(faces, width, height, axis, deadline, timed_out);
        if (timed_out || deadline_reached(deadline)) {
            return -2;
        }
        if (clusters.empty() || clusters.front().weight <= 0.0f) {
            return 0;
        }

        out[0] = clusters.front().x;
        out[1] = clusters.front().y;
        return 1;
    } catch (const std::exception &e) {
        ALOGW("native focal detection failed: %s", e.what());
        return -1;
    } catch (...) {
        ALOGW("native focal detection failed");
        return -1;
    }
}

} // namespace

extern "C" __attribute__((visibility("default")))
int openaver_portrait_count(const uint8_t *rgb, int width, int height, const char *path) {
    if (width > 512 || height > 640) return -1;
    return detect_rgb(rgb, width, height, 20, path, nullptr, 500, 0.71f, true);
}

extern "C" __attribute__((visibility("default")))
int openaver_focal_detect(const uint8_t *rgb, int width, int height,
                          int min_face, const char *cascade_path_utf8,
                          float *out) {
    return detect_rgb(
        rgb, width, height, min_face, cascade_path_utf8, out, 0, 0.71f
    );
}

extern "C" __attribute__((visibility("default")))
int openaver_focal_detect_timed(const uint8_t *rgb, int width, int height,
                                int min_face, const char *cascade_path_utf8,
                                int timeout_ms, float *out) {
    return detect_rgb(
        rgb, width, height, min_face, cascade_path_utf8, out, timeout_ms, 0.71f
    );
}

extern "C" __attribute__((visibility("default")))
int openaver_focal_detect_timed_ratio(const uint8_t *rgb, int width, int height,
                                      int min_face, const char *cascade_path_utf8,
                                      int timeout_ms, float ratio, float *out) {
    return detect_rgb(
        rgb, width, height, min_face, cascade_path_utf8, out, timeout_ms, ratio
    );
}

extern "C" JNIEXPORT jint JNICALL
Java_dev_openaver_mobile_MainActivity_openaverFocalDetect(
        JNIEnv *env, jobject /* this */, jbyteArray jrgb, jint width, jint height,
        jint min_face, jobject context, jfloatArray jout) {
    try {
        if (!jrgb || !jout || !context || min_face <= 0 || !valid_dimensions(width, height)) {
            return 0;
        }
        const int64_t byte_count = int64_t(width) * height * 3;
        if (byte_count > std::numeric_limits<jsize>::max() ||
            env->GetArrayLength(jrgb) < byte_count || env->GetArrayLength(jout) < 2) {
            return 0;
        }

        const auto length = static_cast<jsize>(byte_count);
        std::vector<uint8_t> rgb(length);
        env->GetByteArrayRegion(
            jrgb, 0, length, reinterpret_cast<jbyte *>(rgb.data())
        );
        if (env->ExceptionCheck()) {
            return 0;
        }

        float out[2] = {0.0f, 0.0f};
        const std::string path = cascade_path(env, context);
        if (path.empty()) return 0;
        const int status = detect_rgb(
            rgb.data(), width, height, min_face, path.c_str(), out, 0
        );
        if (status <= 0) {
            return status;
        }
        env->SetFloatArrayRegion(jout, 0, 2, out);
        return env->ExceptionCheck() ? 0 : 1;
    } catch (const std::exception &e) {
        ALOGW("native focal detection failed: %s", e.what());
        return 0;
    } catch (...) {
        ALOGW("native focal detection failed");
        return 0;
    }
}

extern "C" JNIEXPORT jstring JNICALL
Java_dev_openaver_mobile_MainActivity_nativeAbi(JNIEnv *env, jobject /* this */) {
#if defined(__aarch64__)
    return env->NewStringUTF("arm64-v8a");
#elif defined(__x86_64__)
    return env->NewStringUTF("x86_64");
#elif defined(__arm__)
    return env->NewStringUTF("armeabi-v7a");
#elif defined(__i386__)
    return env->NewStringUTF("x86");
#else
    return env->NewStringUTF("unknown");
#endif
}





