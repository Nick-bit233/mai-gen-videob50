#!/usr/bin/env bash
# Run in a MinGW x64 shell with FFmpeg 7.1 and nv-codec-headers n11.1.5.3 sources.
set -eu
ffmpeg=$(cd "$1" && pwd)
headers=$(cd "$2" && pwd)
mkdir -p "$3"
build=$(cd "$3" && pwd)
cd "$build"
prefix=$(cygpath -am "$build/sdk")
sed "s|@@PREFIX@@|$(cygpath -am "$headers")|g" "$headers/ffnvcodec.pc.in" > ffnvcodec.pc
export PKG_CONFIG_PATH="$(cygpath -am "$build")"
"$ffmpeg/configure" --prefix="$prefix" --target-os=mingw32 --arch=x86_64 --pkg-config=pkgconf \
    --disable-autodetect --disable-everything --disable-programs --disable-doc \
    --disable-debug --disable-network --disable-avdevice --disable-avfilter \
    --disable-swscale --disable-swresample --disable-postproc --disable-x86asm \
    --enable-static --disable-shared --enable-ffnvcodec --enable-nvdec --enable-nvenc \
    --enable-protocol=file --enable-demuxer=mov,matroska --enable-muxer=mp4 \
    --enable-parser=h264,hevc,vp9,av1 --enable-hwaccel=h264_nvdec,hevc_nvdec,vp9_nvdec,av1_nvdec \
    --enable-encoder=h264_nvenc
if [[ ${MAKE:-make} == mingw32-make ]]; then
    native_src=$(realpath --relative-to="$build" "$ffmpeg")
    sed -i "s|$ffmpeg|$native_src|g" makefile ffbuild/config.mak
fi
"${MAKE:-make}" SHELL=sh -j"${JOBS:-8}" install
