/* SPDX-License-Identifier: MIT
 * Local HLS stream copy. No interpreter, URL, protocol handlers or video encoder.
 * Input/output are borrowed, seekable descriptors already checked by the queue.
 */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <sys/stat.h>
#include <unistd.h>

#include <libavcodec/codec_par.h>
#include <libavformat/avformat.h>
#include <libavutil/error.h>
#include <libavutil/log.h>
#include <libavutil/mem.h>

enum { TS = 1, MP4 = 2, MKV = 3 };
enum { OK = 0, STOP = 1, INVALID = -1, FULL = -2, IO_ERROR = -3 };
enum { BUF_SIZE = 512 * 1024, MAX_TRACKS = 32 };

// The HLS producer publishes only complete, validated segments. A zero
// watermark seals the input. Negative means pause/cancel or producer failure.
typedef int64_t (*Watermark)(int64_t);

typedef struct {
    int fd;
    int error;
    int transport;
    int64_t position;
    Watermark ready;
    int64_t committed;
    int sealed;
} File;

typedef struct {
    AVStream *output;
    int64_t last_dts;
    int64_t step;
    int64_t correction;
    int seen;
} Track;

static int failed_io(File *f) {
    f->error = (errno == ENOSPC || errno == EFBIG || errno == EDQUOT) ? FULL : IO_ERROR;
    return AVERROR(errno ? errno : EIO);
}

static int read_input(void *opaque, uint8_t *buf, int length) {
    File *f = opaque;
    ssize_t n;
    if (f->ready) {
        if (f->error || f->sealed) return AVERROR_EOF;
        if (f->position == f->committed) {
            int64_t end = f->ready(f->position);
            if (end < 0) {
                f->error = STOP;
                return AVERROR_EXIT;
            }
            if (!end) {
                f->sealed = 1;
                return AVERROR_EOF;
            }
            if (end <= f->position || (f->transport && end % 188)) {
                f->error = INVALID;
                return AVERROR_INVALIDDATA;
            }
            f->committed = end;
        }
        int64_t left = f->committed - f->position;
        if (left < length) length = (int)left;
    }
    do {
        n = f->ready ? pread(f->fd, buf, (size_t)length, f->position)
                     : read(f->fd, buf, (size_t)length);
    } while (n < 0 && errno == EINTR);
    if (n < 0) return failed_io(f);
    if (!n && f->ready) {
        f->error = IO_ERROR;
        return AVERROR(EIO);
    }
    if (f->transport) {
        // HLS segment boundaries can restart TS continuity counters. Check
        // packet alignment and the transport error bit on the original bytes
        // even if the demuxer reports a recoverable counter discontinuity.
        int first = (int)((188 - f->position % 188) % 188);
        for (int i = first; i < n; i += 188) {
            if (buf[i] != 0x47 || (i + 1 < n && (buf[i + 1] & 0x80))) {
                f->error = INVALID;
                return AVERROR_INVALIDDATA;
            }
        }
        if (n && f->position % 188 == 1 && (buf[0] & 0x80)) {
            f->error = INVALID;
            return AVERROR_INVALIDDATA;
        }
    }
    f->position += n;
    return n ? (int)n : AVERROR_EOF;
}

static int write_output(void *opaque, const uint8_t *buf, int length) {
    File *f = opaque;
    int done = 0;
    while (done < length) {
        ssize_t n = write(f->fd, buf + done, (size_t)(length - done));
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return failed_io(f);
        done += (int)n;
    }
    return done;
}

static int64_t seek_file(void *opaque, int64_t offset, int whence) {
    File *f = opaque;
    whence &= ~AVSEEK_FORCE;
    if (whence == AVSEEK_SIZE) {
        struct stat info;
        if (fstat(f->fd, &info) != 0) return failed_io(f);
        return info.st_size;
    }
    if (whence != SEEK_SET && whence != SEEK_CUR && whence != SEEK_END)
        return AVERROR(EINVAL);
    off_t pos = lseek(f->fd, offset, whence);
    if (pos < 0) return failed_io(f);
    f->position = pos;
    return pos;
}

static AVIOContext *file_io(File *f, int writing) {
    uint8_t *buffer = av_malloc(BUF_SIZE);
    if (!buffer) return NULL;
    AVIOContext *io = avio_alloc_context(buffer, BUF_SIZE, writing, f,
        writing ? NULL : read_input, writing ? write_output : NULL,
        f->ready ? NULL : seek_file);
    if (!io) av_free(buffer);
    return io;
}

static void release_io(AVIOContext **io) {
    if (*io) {
        av_freep(&(*io)->buffer);
        avio_context_free(io);
    }
}

static int tracks_for(AVFormatContext *src, AVFormatContext *dst, Track *tracks, int format) {
    int have_video = 0;
    if (src->nb_streams > MAX_TRACKS) return 0;
    for (unsigned i = 0; i < src->nb_streams; ++i) {
        AVStream *stream = src->streams[i];
        const AVCodecParameters *par = stream->codecpar;
        if (stream->disposition & AV_DISPOSITION_ATTACHED_PIC) continue;
        if (par->codec_type != AVMEDIA_TYPE_VIDEO && par->codec_type != AVMEDIA_TYPE_AUDIO)
            continue;
        if (par->codec_type == AVMEDIA_TYPE_VIDEO) have_video = 1;
        if (par->codec_id == AV_CODEC_ID_NONE) return 0;
        // Some TS muxers write unsupported codecs as unplayable private data.
        if (format == TS) {
            switch (par->codec_id) {
            case AV_CODEC_ID_H264: case AV_CODEC_ID_HEVC: case AV_CODEC_ID_MPEG2VIDEO:
            case AV_CODEC_ID_AAC: case AV_CODEC_ID_AC3: case AV_CODEC_ID_EAC3:
            case AV_CODEC_ID_MP2: case AV_CODEC_ID_MP3: break;
            default: return 0;
            }
        }
        AVStream *out = avformat_new_stream(dst, NULL);
        if (!out || avcodec_parameters_copy(out->codecpar, par) < 0) return 0;
        out->codecpar->codec_tag = 0;
        out->time_base = stream->time_base;
        out->avg_frame_rate = stream->avg_frame_rate;
        out->sample_aspect_ratio = stream->sample_aspect_ratio;
        out->disposition = stream->disposition;
        const AVDictionaryEntry *lang = av_dict_get(stream->metadata, "language", NULL, 0);
        if (lang) av_dict_set(&out->metadata, "language", lang->value, 0);
        tracks[i].output = out;
    }
    return have_video;
}

// Concatenated VOD transport segments may restart the decode clock.
// Shift DTS and PTS together so B-frame presentation order is preserved.
static int repair_clock(AVPacket *pkt, Track *track, AVRational time_base) {
    if (pkt->dts == AV_NOPTS_VALUE || pkt->pts == AV_NOPTS_VALUE) return 0;
    int64_t now;
    if (__builtin_add_overflow(pkt->dts, track->correction, &now)) return 0;
    if (track->seen) {
        int64_t diff;
        if (__builtin_sub_overflow(now, track->last_dts, &diff)) return 0;
        if (diff <= 0 || av_compare_ts(diff, time_base, 10, (AVRational){1, 1}) > 0) {
            if (__builtin_add_overflow(track->last_dts, track->step, &now) ||
                __builtin_sub_overflow(now, pkt->dts, &track->correction)) return 0;
        }
    }
    pkt->dts = now;
    if (__builtin_add_overflow(pkt->pts, track->correction, &pkt->pts)) return 0;
    track->last_dts = now;
    if (pkt->duration > 0) track->step = pkt->duration;
    if (!track->step) track->step = 1;
    return 1;
}

// Return codes are deliberately closed. Never pass paths or libav messages to logs.
static int remux(int src_fd, int dst_fd, int source, int target,
                 int (*progress)(int), Watermark ready) {
    File in = {.fd = src_fd, .transport = source == TS, .ready = ready}, out = {.fd = dst_fd};
    struct stat a, b;
    if ((source != TS && source != MP4) || target < TS || target > MKV ||
        (!progress && !ready) || fstat(src_fd, &a) || fstat(dst_fd, &b) ||
        !S_ISREG(a.st_mode) || !S_ISREG(b.st_mode) || b.st_size ||
        (!ready && (a.st_size <= 0 || (source == TS && a.st_size % 188 != 0))) ||
        (a.st_dev == b.st_dev && a.st_ino == b.st_ino) ||
        (!ready && lseek(src_fd, 0, SEEK_SET)) || lseek(dst_fd, 0, SEEK_SET)) return INVALID;
    if (progress && progress(0)) return STOP;

    av_log_set_level(AV_LOG_QUIET);
    const AVInputFormat *fmt = av_find_input_format(source == TS ? "mpegts" : "mov");
    const char *mux = target == TS ? "mpegts" : target == MP4 ? "mp4" : "matroska";
    AVFormatContext *src = avformat_alloc_context(), *dst = NULL;
    AVIOContext *reader = file_io(&in, 0), *writer = file_io(&out, 1);
    AVPacket *packet = av_packet_alloc();
    Track tracks[MAX_TRACKS] = {0};
    int result = INVALID;
    int percent = 0;
    unsigned cycle = 0;
    if (!fmt || !src || !reader || !writer || !packet) goto done;
    src->pb = reader;
    src->flags |= AVFMT_FLAG_CUSTOM_IO;
    src->max_streams = MAX_TRACKS;
    src->probesize = 4 * 1024 * 1024;
    src->max_analyze_duration = 5000000;
    if (avformat_open_input(&src, NULL, fmt, NULL) < 0 ||
        avformat_find_stream_info(src, NULL) < 0) goto done;
    if (avformat_alloc_output_context2(&dst, NULL, mux, NULL) < 0 || !dst) goto done;
    dst->pb = writer;
    dst->flags |= AVFMT_FLAG_CUSTOM_IO | AVFMT_FLAG_AUTO_BSF;
    dst->avoid_negative_ts = AVFMT_AVOID_NEG_TS_MAKE_ZERO;
    if (!tracks_for(src, dst, tracks, target) || avformat_write_header(dst, NULL) < 0)
        goto done;

    for (;;) {
        int ret = av_read_frame(src, packet);
        if (ret == AVERROR_EOF) break;
        if (ret < 0 || packet->stream_index < 0 || packet->stream_index >= MAX_TRACKS)
            goto done;
        Track *track = &tracks[packet->stream_index];
        if (progress && packet->pos >= 0) {
            int p = (int)av_rescale(packet->pos, 99, a.st_size);
            if (p > percent && p < 100) percent = p;
        }
        if (progress && (cycle++ & 255) == 0 && progress(percent)) {
            result = STOP;
            goto done;
        }
        if (!track->output) {
            av_packet_unref(packet);
            continue;
        }
        if (source != TS && (packet->flags & AV_PKT_FLAG_CORRUPT)) goto done;
        AVRational base = src->streams[packet->stream_index]->time_base;
        if (source == TS && !repair_clock(packet, track, base)) goto done;
        track->seen = 1;
        av_packet_rescale_ts(packet, base, track->output->time_base);
        packet->stream_index = track->output->index;
        packet->pos = -1;
        if (av_interleaved_write_frame(dst, packet) < 0 || writer->error < 0) goto done;
    }
    for (unsigned i = 0; i < MAX_TRACKS; ++i) {
        if (tracks[i].output && !tracks[i].seen) goto done;
    }
    if (reader->error < 0 && reader->error != AVERROR_EOF) goto done;
    if (ready && (!in.sealed || in.position <= 0 || fstat(src_fd, &a) ||
                  in.position != a.st_size)) goto done;
    if (av_write_trailer(dst) < 0) goto done;
    avio_flush(writer);
    if (writer->error < 0 || in.error || out.error) goto done;
    if (fstat(dst_fd, &b) || b.st_size < 16) goto done;
    result = progress && progress(100) ? STOP : OK;
done:
    av_packet_free(&packet);
    avformat_close_input(&src);
    avformat_free_context(dst);
    release_io(&reader);
    release_io(&writer);
    return out.error ? out.error : in.error ? in.error : result;
}

__attribute__((visibility("default")))
int openaver_remux(int src_fd, int dst_fd, int source, int target, int (*progress)(int)) {
    return remux(src_fd, dst_fd, source, target, progress, NULL);
}

__attribute__((visibility("default")))
int openaver_remux_live(int src_fd, int dst_fd, Watermark ready) {
    return remux(src_fd, dst_fd, TS, MP4, NULL, ready);
}

/* The general streaming entry accepts only the four HLS container changes.
 * Keep openaver_remux_live above for clients with the original MP4 ABI. */
__attribute__((visibility("default")))
int openaver_remux_stream(int src_fd, int dst_fd, int source, int target, Watermark ready) {
    if (!ready || source == target) return INVALID;
    return remux(src_fd, dst_fd, source, target, NULL, ready);
}
