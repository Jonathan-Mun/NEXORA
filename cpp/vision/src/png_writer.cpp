#include "png_writer.hpp"

#include <png.h>

static void write_cb(png_structp png, png_bytep data, png_size_t len) {
    auto* v = static_cast<std::vector<uint8_t>*>(png_get_io_ptr(png));
    v->insert(v->end(), data, data + len);
}

static void flush_cb(png_structp) {}

bool encode_png(const Frame& f, std::vector<uint8_t>& out) {
    out.clear();
    if (f.empty()) return false;
    png_structp png = png_create_write_struct(PNG_LIBPNG_VER_STRING, nullptr, nullptr, nullptr);
    if (!png) return false;
    png_infop info = png_create_info_struct(png);
    if (!info) {
        png_destroy_write_struct(&png, nullptr);
        return false;
    }
    // Aucun objet C++ à destructeur n'est créé après setjmp : un longjmp d'erreur reste sûr.
    if (setjmp(png_jmpbuf(png))) {
        png_destroy_write_struct(&png, &info);
        return false;
    }
    png_set_write_fn(png, &out, write_cb, flush_cb);
    png_set_compression_level(png, 3);
    png_set_filter(png, 0, PNG_FILTER_SUB);
    png_set_IHDR(png, info, static_cast<png_uint_32>(f.w), static_cast<png_uint_32>(f.h), 8, PNG_COLOR_TYPE_RGB,
                 PNG_INTERLACE_NONE, PNG_COMPRESSION_TYPE_DEFAULT, PNG_FILTER_TYPE_DEFAULT);
    png_write_info(png, info);
    for (int y = 0; y < f.h; ++y)
        png_write_row(png, const_cast<png_bytep>(&f.rgb[static_cast<size_t>(y) * f.w * 3]));
    png_write_end(png, nullptr);
    png_destroy_write_struct(&png, &info);
    return true;
}
