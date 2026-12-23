// Cœur de l'agent de vision : exécute les commandes (ping, info, windows, capture) et prépare les images.
#pragma once
#include <deque>
#include <memory>
#include <string>
#include <vector>

#include "frame.hpp"
#include "json.hpp"
#include "x11_capture.hpp"

struct Err {
    std::string code, msg;
};

struct CapOpts {
    enum Target { Screen, Region, Window, Active } target = Screen;
    Rect region;
    unsigned long window_id = 0;
    double scale = 1.0;
    int max_side = 1600;   // plus grand côté de l'image envoyée (0 = taille réelle)
    bool inline_b64 = false;
    bool save = true;
    std::string out;       // chemin imposé : accepté seulement en ligne de commande
};

struct Rendered {
    std::vector<uint8_t> bytes;
    std::string mime;
    int w = 0, h = 0;
};

class Service {
public:
    struct Config {
        std::string dir;
        bool allow_out = false;
    };
    enum class Backend { X11, External, None };

    explicit Service(Config c) : cfg_(std::move(c)) {}

    std::string handle(const nj::Value& req);  // une ligne JSON de réponse

    bool parse_opts(const nj::Value& req, CapOpts& o, Err& e) const;
    bool can_watch(Err& e);
    bool grab(const CapOpts& o, Frame& f, Rect& used, Err& e);
    bool render(const Frame& f, const CapOpts& o, Rendered& r, Err& e) const;
    bool store(const std::string& path, const std::vector<uint8_t>& bytes, Err& e) const;
    const std::string& dir() const { return cfg_.dir; }
    void clean_dir();

    static std::string error_json(const Err& e);
    static std::string with_id(const nj::Value& req, std::string reply);

private:
    Config cfg_;
    std::unique_ptr<X11Capturer> x_;
    std::deque<std::string> kept_;
    unsigned counter_ = 0;
    long long last_capture_ms_ = 0;

    X11Capturer* x11();
    Backend backend();
    std::string new_path(const std::string& ext);
    void retain(const std::string& path);
    std::string pointer_json();
    std::string info();
    std::string windows();
    std::string capture(const nj::Value& req);
    std::string capture_external(const CapOpts& o);
};
