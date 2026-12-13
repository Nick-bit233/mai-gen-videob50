// MP4 -> mapped NVDEC surface -> fused CUDA compositor -> NVENC surface -> MP4.
#include <cuda.h>
extern "C" {
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/hwcontext_cuda.h>
#include <libavutil/opt.h>
}
#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#ifdef EMBED_CUDA_KERNEL
#include "kernels.h"
#endif

namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
static void check(int rc, const char* op) {
    if (rc >= 0) return;
    char msg[AV_ERROR_MAX_STRING_SIZE]{};
    av_strerror(rc, msg, sizeof(msg));
    throw std::runtime_error(std::string(op) + ": " + msg);
}
static void cuda(CUresult rc, const char* op) {
    if (rc == CUDA_SUCCESS) return;
    const char* err = nullptr;
    cuGetErrorString(rc, &err);
    throw std::runtime_error(std::string(op) + ": " + (err ? err : "CUDA error"));
}
template<class T, void (*Free)(T**)>
struct Release { void operator()(T* value) const { Free(&value); } };
template<class T, void (*Free)(T**)> using Owned = std::unique_ptr<T, Release<T,Free>>;
using Frame = Owned<AVFrame,av_frame_free>;
using Packet = Owned<AVPacket,av_packet_free>;
using Codec = Owned<AVCodecContext,avcodec_free_context>;
using Buffer = Owned<AVBufferRef,av_buffer_unref>;
using Input = Owned<AVFormatContext,avformat_close_input>;
template<class T> T* required(T* ptr) { if (!ptr) throw std::bad_alloc(); return ptr; }

struct Scene {
    CUdeviceptr y{}, uv{}, layer{};
    int yp{}, uvp{}, w{}, h{}, left{}, top{}, width{}, height{}, full{}, bt709{};
    float brightness{};
    int stretch{};
};
static_assert(sizeof(Scene)==72);
struct Clip {
    int frames, loop;
    double seek;
    double center_x = -1;
    Scene scene;
    std::string file, texture;
};
struct DeviceTexture {
    CUdeviceptr ptr{};
    ~DeviceTexture() { if (ptr) cuMemFree(ptr); }
};
static AVPixelFormat cuda_format(AVCodecContext*, const AVPixelFormat* options) {
    for (; *options!=AV_PIX_FMT_NONE; ++options) if (*options==AV_PIX_FMT_CUDA) return *options;
    return AV_PIX_FMT_NONE;
}

class VideoSource {
    Input input;
    Codec codec;
    AVStream* stream{};
    Packet packet{required(av_packet_alloc())};
    Frame current{required(av_frame_alloc())}, next{required(av_frame_alloc())};
    bool drained = false, started = false;
    int64_t last_target = AV_NOPTS_VALUE;
    bool decode() {
        av_frame_unref(next.get());
        for (;;) {
            int rc = avcodec_receive_frame(codec.get(),next.get());
            if (rc==0) {
                auto* pool = next->hw_frames_ctx ? reinterpret_cast<AVHWFramesContext*>(next->hw_frames_ctx->data) : nullptr;
                if (!pool || next->format!=AV_PIX_FMT_CUDA || pool->sw_format!=AV_PIX_FMT_NV12 ||
                    !next->data[0] || !next->data[1] || next->best_effort_timestamp==AV_NOPTS_VALUE)
                    throw std::runtime_error("Expected a timestamped 8-bit NV12 CUDA surface");
                return true;
            }
            if (rc==AVERROR_EOF) return false;
            if (rc!=AVERROR(EAGAIN)) check(rc,"receive decoded frame");
            if (drained) throw std::runtime_error("Decoder did not finish draining");
            do {
                av_packet_unref(packet.get());
                rc = av_read_frame(input.get(),packet.get());
            } while (rc>=0 && packet->stream_index!=stream->index);
            if (rc==AVERROR_EOF) drained=true;
            else check(rc,"read compressed packet");
            check(avcodec_send_packet(codec.get(),drained ? nullptr : packet.get()),"send packet to NVDEC");
        }
    }
public:
    VideoSource(const std::string& path, AVBufferRef* device) {
        AVFormatContext* raw = nullptr;
        check(avformat_open_input(&raw,path.c_str(),nullptr,nullptr),"open input");
        input.reset(raw);
        int idx = av_find_best_stream(raw,AVMEDIA_TYPE_VIDEO,-1,-1,nullptr,0);
        check(idx,"find video track");
        stream = raw->streams[idx];
        auto* decoder = avcodec_find_decoder(stream->codecpar->codec_id);
        if (!decoder) throw std::runtime_error("Decoder unavailable");
        codec.reset(required(avcodec_alloc_context3(decoder)));
        check(avcodec_parameters_to_context(codec.get(),stream->codecpar),"video parameters");
        codec->get_format = cuda_format;
        codec->hw_device_ctx = required(av_buffer_ref(device));
        codec->pkt_timebase = stream->time_base;
        codec->thread_count = 1;
        // Export the mapped NVDEC surface. The loop holds at most two output frames.
        codec->hwaccel_flags |= AV_HWACCEL_FLAG_UNSAFE_OUTPUT;
        codec->extra_hw_frames = 4;
        check(avcodec_open2(codec.get(),decoder,nullptr),"open hardware decoder");
    }
    AVFrame* at(double seconds, bool loop) {
        int64_t tick = std::llround(seconds / av_q2d(stream->time_base));
        if (loop) {
            if (stream->duration<=0) throw std::runtime_error("Looping input needs a known duration");
            tick %= stream->duration;
        }
        tick += stream->start_time==AV_NOPTS_VALUE ? 0 : stream->start_time;
        if (!started || tick<last_target) {
            av_frame_unref(current.get()); av_frame_unref(next.get());
            check(av_seek_frame(input.get(),stream->index,tick,AVSEEK_FLAG_BACKWARD),"seek to source time");
            avcodec_flush_buffers(codec.get());
            drained=false; started=true;
            if (!decode()) throw std::runtime_error("No frame at requested source time");
        }
        last_target=tick;
        while (next->buf[0] && (!current->buf[0] || next->best_effort_timestamp<=tick)) {
            av_frame_unref(current.get());
            av_frame_move_ref(current.get(),next.get());
            decode();
        }
        return current.get();
    }
};

class ActiveClip {
    Clip clip;
    DeviceTexture texture;
    std::unique_ptr<VideoSource> source;
public:
    ActiveClip(const Clip& spec, int w, int h, AVBufferRef* device) : clip(spec) {
        std::vector<unsigned char> data(size_t(w)*h*4);
        std::ifstream file(fs::u8path(clip.texture),std::ios::binary);
        if (!file.read(reinterpret_cast<char*>(data.data()),data.size()))
            throw std::runtime_error("Cannot read prepared static RGBA layer");
        cuda(cuMemAlloc(&texture.ptr,data.size()),"allocate static layer");
        cuda(cuMemcpyHtoD(texture.ptr,data.data(),data.size()),"upload static layer");
        clip.scene.layer = texture.ptr;
        if (!clip.file.empty()) source = std::make_unique<VideoSource>(clip.file,device);
    }
    Scene at(int frame, int fps) {
        Scene s = clip.scene;
        if (!source) return s;
        AVFrame* f = source->at(clip.seek + double(frame)/fps,clip.loop);
        s.y = reinterpret_cast<CUdeviceptr>(f->data[0]); s.uv = reinterpret_cast<CUdeviceptr>(f->data[1]);
        s.yp = f->linesize[0]; s.uvp = f->linesize[1]; s.w = f->width; s.h = f->height;
        if (!clip.loop && clip.center_x >= 0 && s.w > s.h) {
            // Move both NV12 planes to the same chroma-aligned crop boundary.
            int left = std::clamp(int(std::lround(clip.center_x*s.w - s.h*.5)), 0, s.w-s.h) & ~1;
            s.y += left;
            s.uv += left;
            s.w = s.h;
        }
        s.full = f->color_range == AVCOL_RANGE_JPEG;
        if (f->colorspace!=AVCOL_SPC_BT709 && f->colorspace!=AVCOL_SPC_UNSPECIFIED &&
            f->colorspace!=AVCOL_SPC_SMPTE170M && f->colorspace!=AVCOL_SPC_BT470BG)
            throw std::runtime_error("Unsupported input color matrix");
        s.bt709 = f->colorspace==AVCOL_SPC_BT709;
        return s;
    }
};

struct OutputCloser {
    void operator()(AVFormatContext* fmt) const { if (fmt->pb) avio_closep(&fmt->pb); avformat_free_context(fmt); }
};
class Encoder {
    std::unique_ptr<AVFormatContext,OutputCloser> output;
    Buffer pool;
    Codec codec;
    AVStream* stream{};
    Packet packet{required(av_packet_alloc())};
public:
    Encoder(const char* path, AVBufferRef* device, int w, int h, int fps, int bitrate, const char* preset) {
        AVFormatContext* fmt = nullptr;
        check(avformat_alloc_output_context2(&fmt,nullptr,"mp4",path),"open MP4 muxer");
        output.reset(fmt);
        pool.reset(required(av_hwframe_ctx_alloc(device)));
        auto* frames = reinterpret_cast<AVHWFramesContext*>(pool->data);
        frames->format=AV_PIX_FMT_CUDA; frames->sw_format=AV_PIX_FMT_NV12; frames->width=w; frames->height=h;
        check(av_hwframe_ctx_init(pool.get()),"initialize CUDA output pool");
        const auto* encoder = avcodec_find_encoder_by_name("h264_nvenc");
        if (!encoder) throw std::runtime_error("h264_nvenc is unavailable");
        codec.reset(required(avcodec_alloc_context3(encoder)));
        codec->width=w; codec->height=h; codec->time_base={1,fps}; codec->framerate={fps,1};
        codec->pix_fmt=AV_PIX_FMT_CUDA; codec->hw_frames_ctx=required(av_buffer_ref(pool.get()));
        codec->bit_rate=bitrate; codec->colorspace=AVCOL_SPC_BT709; codec->color_range=AVCOL_RANGE_MPEG;
        codec->color_primaries=AVCOL_PRI_BT709; codec->color_trc=AVCOL_TRC_BT709;
        if (fmt->oformat->flags & AVFMT_GLOBALHEADER) codec->flags|=AV_CODEC_FLAG_GLOBAL_HEADER;
        check(av_opt_set(codec->priv_data,"preset",preset,0),"NVENC preset");
        check(av_opt_set(codec->priv_data,"tune","hq",0),"NVENC tune");
        check(avcodec_open2(codec.get(),encoder,nullptr),"open NVENC");
        stream=required(avformat_new_stream(fmt,nullptr));
        stream->time_base=codec->time_base; stream->avg_frame_rate=codec->framerate;
        check(avcodec_parameters_from_context(stream->codecpar,codec.get()),"mux parameters");
        check(avio_open(&fmt->pb,path,AVIO_FLAG_WRITE),"open output");
        check(avformat_write_header(fmt,nullptr),"write MP4 header");
    }
    Frame surface(int pts) {
        Frame frame(required(av_frame_alloc()));
        check(av_hwframe_get_buffer(pool.get(),frame.get(),0),"get NVENC input surface");
        frame->pts=pts; frame->duration=1; frame->time_base=codec->time_base;
        return frame;
    }
    void send(AVFrame* frame) {
        check(avcodec_send_frame(codec.get(),frame),"submit surface to NVENC");
        for (;;) {
            int rc=avcodec_receive_packet(codec.get(),packet.get());
            if (rc==AVERROR_EOF || rc==AVERROR(EAGAIN)) break;
            check(rc,"receive encoded packet");
            packet->duration=1;
            av_packet_rescale_ts(packet.get(),codec->time_base,stream->time_base);
            packet->stream_index=stream->index;
            check(av_interleaved_write_frame(output.get(),packet.get()),"mux packet");
        }
        if (!frame) check(av_write_trailer(output.get()),"finish MP4");
    }
};

static void render(const char* plan,const char* module,const char* output) {
    std::ifstream input(fs::u8path(plan));
    int w,h,fps,fade,bitrate,count;
    std::string preset;
    if (!(input>>w>>h>>fps>>fade>>bitrate>>preset>>count) || w<2 || h<2 || w%2 || h%2 ||
        fps<1 || fade<0 || count<1) throw std::runtime_error("Invalid render plan");
    std::vector<Clip> clips(count);
    std::vector<int> starts(count);
    for (int i=0;i<count;++i) {
        auto& c=clips[i]; auto& s=c.scene;
        if (!(input>>c.frames>>c.seek>>c.loop>>s.left>>s.top>>s.width>>s.height>>s.brightness>>
              std::quoted(c.file)>>std::quoted(c.texture)) || c.frames<=0 ||
              (count>1 && (c.frames<=fade || (i>0 && i+1<count && c.frames<2*fade))))
            throw std::runtime_error("Invalid clip or overlapping three-way transition");
        std::string tail;
        std::getline(input,tail);
        std::istringstream extra(tail);
        double center;
        if (extra >> center) c.center_x = center;
        if (i) starts[i]=starts[i-1]+clips[i-1].frames-fade;
        s.stretch=c.loop;
        c.texture=(fs::u8path(plan).parent_path()/fs::u8path(c.texture)).u8string();
    }
    AVBufferRef* raw=nullptr;
    check(av_hwdevice_ctx_create(&raw,AV_HWDEVICE_TYPE_CUDA,"0",nullptr,0),"create CUDA device");
    Buffer device(raw);
    auto* hw=reinterpret_cast<AVHWDeviceContext*>(raw->data);
    auto* cu=reinterpret_cast<AVCUDADeviceContext*>(hw->hwctx);
    cuda(cuCtxPushCurrent(cu->cuda_ctx),"activate FFmpeg CUDA context");
    struct Pop { ~Pop(){ CUcontext ignored; cuCtxPopCurrent(&ignored); } } pop;
    CUmodule mod{};
    if (module) {
        cuda(cuModuleLoad(&mod,module),"load compiled CUDA module");
    }
#ifdef EMBED_CUDA_KERNEL
    else {
        CUdevice gpu;
        int major, minor;
        cuda(cuCtxGetDevice(&gpu),"get active GPU");
        cuda(cuDeviceGetAttribute(&major, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR, gpu),"GPU architecture");
        cuda(cuDeviceGetAttribute(&minor, CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR, gpu),"GPU architecture");
        const unsigned char* kernel = portable_ptx;
        for (const auto& image : kernels)
            if (major == image.major && minor >= image.minor) kernel = image.data;
        CUresult rc = cuModuleLoadData(&mod,kernel);
        if (rc != CUDA_SUCCESS && kernel != portable_ptx) rc = cuModuleLoadData(&mod,portable_ptx);
        cuda(rc,"load embedded CUDA compositor");
    }
#endif
    struct Unload { CUmodule m; ~Unload(){cuModuleUnload(m);} } unload{mod};
    CUfunction kernel;
    cuda(cuModuleGetFunction(&kernel,mod,"compose"),"find compose kernel");
    Encoder encoder(output,device.get(),w,h,fps,bitrate,preset.c_str());
    std::vector<std::unique_ptr<ActiveClip>> live(count);
    int total=starts.back()+clips.back().frames, oldest=0;
    auto start=Clock::now();
    auto scene=[&](int i,int n){
        try {
            if (!live[i]) live[i]=std::make_unique<ActiveClip>(clips[i],w,h,device.get());
            return live[i]->at(n-starts[i],fps);
        } catch (const std::exception& e) {
            throw std::runtime_error(fs::u8path(clips[i].file).filename().u8string()+": "+e.what());
        }
    };
    for (int n=0;n<total;++n) {
        if (n==starts[oldest]+clips[oldest].frames) live[oldest++].reset();
        Scene a=scene(oldest,n), b{};
        float mix=0;
        if (oldest+1<count && n>=starts[oldest+1]) {
            b=scene(oldest+1,n);
            mix=float(n-starts[oldest+1])/fade;
        }
        Frame out=encoder.surface(n);
        void* args[]={&a,&b,&mix,&out->data[0],&out->data[1],&out->linesize[0],&out->linesize[1],&w,&h};
        cuda(cuLaunchKernel(kernel,(w+31)/32,(h+15)/16,1,16,8,1,0,cu->stream,args,nullptr),"compose into encoder surface");
        // The next step can release a mapped decoder surface. Fence its last read first.
        cuda(cuStreamSynchronize(cu->stream),"wait for completed NV12 surface");
        encoder.send(out.get());
        if ((n+1)%fps==0 || n+1==total) std::cout<<"progress "<<n+1<<" "<<total<<std::endl;
    }
    encoder.send(nullptr);
    double elapsed=std::chrono::duration<double>(Clock::now()-start).count();
    std::cout<<"frames="<<total<<" static_uploads="<<count<<" native_loop_s="<<elapsed<<" fps="<<total/elapsed<<"\n";
}
int main(int argc,char** argv) {
    try {
#ifdef EMBED_CUDA_KERNEL
        if (argc==3) { render(argv[1],nullptr,argv[2]); return 0; }
#endif
        if (argc!=4) throw std::runtime_error("Usage: render plan.txt [compose.cubin] output.mp4");
        render(argv[1],argv[2],argv[3]);
        return 0;
    } catch (const std::exception& e) { std::cerr<<e.what()<<"\n"; return 1; }
}
