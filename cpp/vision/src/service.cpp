#include "service.hpp"

#include <dirent.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#include <chrono>
#include <cstring>
#include <fstream>
#include <thread>

#include "png_writer.hpp"

extern char** environ;

namespace {
const char* kVersion = "0.1.0";
const size_t kKeep = 50;              // captures conservées sur disque
const long long kMinCaptureGapMs = 80;  // garde-fou : pas de rafale de captures à la demande

long long now_ms() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}

std::string session_type() {
    const char* t = getenv("XDG_SESSION_TYPE");
    if (t && *t) return t;
    if (getenv("WAYLAND_DISPLAY")) return "wayland";
    if (getenv("DISPLAY")) return "x11";
    return "unknown";
}

bool in_path(const std::string& prog) {
    const char* p = getenv("PATH");
    if (!p) return false;
    std::string path = p;
    size_t start = 0;
    while (start <= path.size()) {
        size_t end = path.find(':', start);
        if (end == std::string::npos) end = path.size();
        std::string dir = path.substr(start, end - start);
        if (!dir.empty() && access((dir + "/" + prog).c_str(), X_OK) == 0) return true;
        start = end + 1;
    }
    return false;
}

// Outils de capture externes (Wayland) : programme + arguments, '@' est remplacé par le fichier de sortie.
std::vector<std::string> external_cmd(const std::string& file) {
    struct C {
        const char* prog;
        std::vector<const char*> args;
    };
    const C candidates[] = {
        {"grim", {"@"}},
        {"gnome-screenshot", {"-f", "@"}},
        {"spectacle", {"-b", "-n", "-o", "@"}},
    };
    for (const auto& c : candidates) {
        if (!in_path(c.prog)) continue;
        std::vector<std::string> argv{c.prog};
        for (const char* a : c.args) argv.push_back(strcmp(a, "@") == 0 ? file : a);
        return argv;
    }
    return {};
}

bool run_external(const std::vector<std::string>& argv, int timeout_ms) {
    std::vector<char*> av;
    for (const auto& a : argv) av.push_back(const_cast<char*>(a.c_str()));
    av.push_back(nullptr);
    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_addopen(&fa, 1, "/dev/null", O_WRONLY, 0);
    posix_spawn_file_actions_addopen(&fa, 2, "/dev/null", O_WRONLY, 0);
    pid_t pid;
    int rc = posix_spawnp(&pid, av[0], &fa, nullptr, av.data(), environ);
    posix_spawn_file_actions_destroy(&fa);
    if (rc != 0) return false;
    for (int waited = 0; waited <= timeout_ms; waited += 20) {
        int status = 0;
        pid_t r = waitpid(pid, &status, WNOHANG);
        if (r == pid) return WIFEXITED(status) && WEXITSTATUS(status) == 0;
        if (r < 0) return false;
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
    kill(pid, SIGKILL);
    waitpid(pid, nullptr, 0);
    return false;
}

bool read_file(const std::string& path, std::vector<uint8_t>& out) {
    std::ifstream f(path, std::ios::binary);
    if (!f) return false;
    out.assign(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());
    return true;
}

bool png_dims(const std::vector<uint8_t>& b, int& w, int& h) {
    if (b.size() < 24 || memcmp(b.data(), "\x89PNG", 4) != 0) return false;
    w = (b[16] << 24) | (b[17] << 16) | (b[18] << 8) | b[19];
    h = (b[20] << 24) | (b[21] << 16) | (b[22] << 8) | b[23];
    return w > 0 && h > 0;
}

bool int_value(const nj::Value& v, int lo, int hi, int& out) {
    if (v.type != nj::Value::Num || v.n != std::floor(v.n) || v.n < lo || v.n > hi) return false;
    out = static_cast<int>(v.n);
    return true;
}
}  // namespace

std::string Service::error_json(const Err& e) {
    return nj::Out().boolean("ok", false).str("error", e.code).str("message", e.msg).done();
}

// Recopie l'"id" de la requête dans la réponse pour que le client associe les deux.
std::string Service::with_id(const nj::Value& req, std::string reply) {
    const nj::Value* id = req.get("id");
    if (!id || reply.size() < 2 || reply[0] != '{') return reply;
    std::string raw;
    if (id->type == nj::Value::Str) {
        raw = nj::quote(id->s);
    } else if (id->type == nj::Value::Num) {
        char buf[40];
        snprintf(buf, sizeof buf, "%.15g", id->n);
        raw = buf;
    } else {
        return reply;
    }
    reply.insert(1, "\"id\":" + raw + (reply.size() > 2 ? "," : ""));
    return reply;
}

X11Capturer* Service::x11() {
    if (!x_) {
        auto c = std::make_unique<X11Capturer>();
        std::string err;
        if (!c->open(err)) return nullptr;
        x_ = std::move(c);
    }
    return x_.get();
}

Service::Backend Service::backend() {
    bool external = !external_cmd("x").empty();
    if (session_type() == "wayland" && external) return Backend::External;
    if (x11()) return Backend::X11;
    return external ? Backend::External : Backend::None;
}

std::string Service::new_path(const std::string& ext) {
    return cfg_.dir + "/cap-" + std::to_string(getpid()) + "-" + std::to_string(++counter_) + ext;
}

void Service::retain(const std::string& path) {
    kept_.push_back(path);
    while (kept_.size() > kKeep) {
        unlink(kept_.front().c_str());
        kept_.pop_front();
    }
}

void Service::clean_dir() {
    DIR* d = opendir(cfg_.dir.c_str());
    if (!d) return;
    while (dirent* e = readdir(d)) {
        std::string n = e->d_name;
        if (n.rfind("cap-", 0) == 0 || n.rfind("watch-", 0) == 0) unlink((cfg_.dir + "/" + n).c_str());
    }
    closedir(d);
}

bool Service::store(const std::string& path, const std::vector<uint8_t>& bytes, Err& e) const {
    std::string tmp = path + ".tmp";
    int fd = open(tmp.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) {
        e = {"write_failed", "écriture impossible (" + path + "): " + strerror(errno)};
        return false;
    }
    size_t off = 0;
    while (off < bytes.size()) {
        ssize_t n = write(fd, bytes.data() + off, bytes.size() - off);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
            close(fd);
            unlink(tmp.c_str());
            e = {"write_failed", std::string("écriture interrompue: ") + strerror(errno)};
            return false;
        }
        off += static_cast<size_t>(n);
    }
    close(fd);
    if (rename(tmp.c_str(), path.c_str()) != 0) {
        unlink(tmp.c_str());
        e = {"write_failed", std::string("renommage impossible: ") + strerror(errno)};
        return false;
    }
    return true;
}

bool Service::parse_opts(const nj::Value& req, CapOpts& o, Err& e) const {
    auto bad = [&](const std::string& m) {
        e = {"bad_request", m};
        return false;
    };
    if (const nj::Value* r = req.get("region")) {
        int v[4];
        if (r->type != nj::Value::Arr || r->a.size() != 4) return bad("region: [x, y, largeur, hauteur] attendu");
        for (int i = 0; i < 4; ++i)
            if (!int_value(r->a[i], i < 2 ? -32768 : 1, 32768, v[i])) return bad("region: entiers valides attendus");
        o.region = Rect{v[0], v[1], v[2], v[3]};
        o.target = CapOpts::Region;
    }
    std::string target = req.str("target");
    if (target == "active_window") o.target = CapOpts::Active;
    else if (!target.empty() && target != "screen") return bad("target: 'screen' ou 'active_window'");
    if (const nj::Value* w = req.get("window_id")) {
        if (w->type != nj::Value::Num || w->n < 1) return bad("window_id invalide");
        o.window_id = static_cast<unsigned long>(w->n);
        o.target = CapOpts::Window;
    }
    if (const nj::Value* s = req.get("scale")) {
        if (s->type != nj::Value::Num || s->n <= 0 || s->n > 1) return bad("scale: nombre dans ]0, 1]");
        o.scale = s->n;
    }
    if (const nj::Value* m = req.get("max_side")) {
        int v;
        if (!int_value(*m, 0, 16384, v) || (v != 0 && v < 16)) return bad("max_side: 0 ou entier entre 16 et 16384");
        o.max_side = v;
    }
    std::string fmt = req.str("format", "png");
    if (fmt != "png") return bad("format: seul 'png' est pris en charge");
    o.inline_b64 = req.flag("inline", false);
    o.save = req.flag("save", true);
    if (!o.inline_b64 && !o.save) return bad("inline=false et save=false : rien à renvoyer");
    if (req.has("out")) {
        if (!cfg_.allow_out) return bad("out: réservé à la ligne de commande");
        o.out = req.str("out");
        if (o.out.empty()) return bad("out vide");
    }
    return true;
}

bool Service::can_watch(Err& e) {
    if (backend() != Backend::X11) {
        e = {"unsupported_backend", "la surveillance continue exige la capture X11"};
        return false;
    }
    return true;
}

bool Service::grab(const CapOpts& o, Frame& f, Rect& used, Err& e) {
    X11Capturer* x = x11();
    if (!x) {
        e = {"display_unavailable", "affichage X11 indisponible"};
        return false;
    }
    switch (o.target) {
        case CapOpts::Screen: used = Rect{0, 0, x->width(), x->height()}; break;
        case CapOpts::Region: used = o.region; break;
        case CapOpts::Window:
            if (!x->window_rect(o.window_id, used)) {
                e = {"no_window", "fenêtre introuvable ou non visible"};
                return false;
            }
            break;
        case CapOpts::Active: {
            WinInfo w;
            if (!x->active_window(w)) {
                e = {"no_active_window", "aucune fenêtre active détectée (gestionnaire de fenêtres compatible EWMH requis)"};
                return false;
            }
            used = w.r;
            break;
        }
    }
    // Zone ramenée aux limites de l'écran, pour que "used" reflète ce qui est réellement capturé.
    int x0 = std::max(0, used.x), y0 = std::max(0, used.y);
    int x1 = std::min(x->width(), used.x + used.w), y1 = std::min(x->height(), used.y + used.h);
    used = Rect{x0, y0, x1 - x0, y1 - y0};
    std::string msg;
    if (!x->grab(used, f, msg)) {
        e = {used.w <= 0 || used.h <= 0 ? "bad_region" : "capture_failed", msg};
        return false;
    }
    return true;
}

bool Service::render(const Frame& f, const CapOpts& o, Rendered& r, Err& e) const {
    int dw, dh;
    fit_size(f.w, f.h, o.scale, o.max_side, dw, dh);
    bool same = dw == f.w && dh == f.h;
    Frame small;
    if (!same) small = resize_box(f, dw, dh);
    if (!encode_png(same ? f : small, r.bytes)) {
        e = {"encode_failed", "encodage PNG impossible"};
        return false;
    }
    r.mime = "image/png";
    r.w = dw;
    r.h = dh;
    return true;
}

std::string Service::pointer_json() {
    int x, y;
    X11Capturer* c = x_.get();
    if (c && c->pointer(x, y)) return nj::Out().i64("x", x).i64("y", y).done();
    return "null";
}

std::string Service::info() {
    nj::Out o;
    o.boolean("ok", true).str("version", kVersion).str("session", session_type()).num("max_fps", 5);
    switch (backend()) {
        case Backend::X11: {
            o.str("backend", "x11").i64("width", x_->width()).i64("height", x_->height());
            if (const char* d = getenv("DISPLAY")) o.str("display", d);
            o.raw("pointer", pointer_json());
            if (session_type() == "wayland")
                o.str("warning", "session Wayland : la capture X11 ne voit que les applications XWayland. "
                                 "Installez grim (wlroots) ou gnome-screenshot/spectacle pour un écran complet.");
            break;
        }
        case Backend::External: {
            auto argv = external_cmd("x");
            o.str("backend", "external").str("tool", argv.empty() ? "" : argv[0]);
            o.str("note", "capture plein écran uniquement (pas de région, d'échelle, de fenêtres ni de surveillance)");
            break;
        }
        case Backend::None:
            o.str("backend", "none").str("hint", "aucun affichage X11 joignable et aucun outil de capture externe trouvé");
            break;
    }
    return o.done();
}

std::string Service::windows() {
    X11Capturer* x = x11();
    if (!x) return error_json({"unsupported_backend", "liste des fenêtres : X11 uniquement"});
    std::string arr = "[";
    bool first = true;
    for (const auto& w : x->windows()) {
        if (!first) arr += ',';
        first = false;
        arr += nj::Out()
                   .i64("id", static_cast<long long>(w.id))
                   .str("title", w.title)
                   .i64("x", w.r.x)
                   .i64("y", w.r.y)
                   .i64("width", w.r.w)
                   .i64("height", w.r.h)
                   .boolean("active", w.active)
                   .done();
    }
    return nj::Out().boolean("ok", true).raw("windows", arr + "]").done();
}

std::string Service::capture_external(const CapOpts& o) {
    if (o.target != CapOpts::Screen || o.scale != 1.0) {
        return error_json({"unsupported_backend", "outil externe : seule la capture plein écran sans mise à l'échelle est disponible"});
    }
    auto t0 = now_ms();
    std::string path = o.out.empty() ? new_path(".png") : o.out;
    auto argv = external_cmd(path);
    if (argv.empty() || !run_external(argv, 8000)) {
        unlink(path.c_str());
        return error_json({"capture_failed", "l'outil de capture externe a échoué"});
    }
    chmod(path.c_str(), 0600);
    std::vector<uint8_t> bytes;
    int w = 0, h = 0;
    if (!read_file(path, bytes) || !png_dims(bytes, w, h)) {
        unlink(path.c_str());
        return error_json({"capture_failed", "fichier de capture illisible"});
    }
    nj::Out out;
    out.boolean("ok", true).str("mime", "image/png").i64("width", w).i64("height", h).i64("bytes", static_cast<long long>(bytes.size()));
    if (o.save) {
        out.str("path", path);
        if (o.out.empty()) retain(path);
    } else {
        unlink(path.c_str());
    }
    if (o.inline_b64) out.str("data_base64", base64(bytes));
    out.i64("ms", now_ms() - t0).str("backend", "external");
    return out.done();
}

std::string Service::capture(const nj::Value& req) {
    CapOpts o;
    Err e;
    if (!parse_opts(req, o, e)) return error_json(e);
    long long t0 = now_ms();
    if (last_capture_ms_ && t0 - last_capture_ms_ < kMinCaptureGapMs) {
        return nj::Out().boolean("ok", false).str("error", "rate_limited").str("message", "captures trop rapprochées")
            .i64("retry_ms", kMinCaptureGapMs - (t0 - last_capture_ms_)).done();
    }
    last_capture_ms_ = t0;
    Backend b = backend();
    if (b == Backend::External) return capture_external(o);
    if (b != Backend::X11) {
        return error_json({"display_unavailable", "aucun affichage X11 joignable et aucun outil de capture externe"});
    }
    Frame f;
    Rect used;
    if (!grab(o, f, used, e)) return error_json(e);
    Rendered r;
    if (!render(f, o, r, e)) return error_json(e);
    std::string grid_id = grid_hash(luma_grid(f));
    nj::Out out;
    out.boolean("ok", true);
    if (o.save) {
        std::string path = o.out.empty() ? new_path(".png") : o.out;
        if (!store(path, r.bytes, e)) return error_json(e);
        if (o.out.empty()) retain(path);
        out.str("path", path);
    }
    out.str("mime", r.mime).i64("width", r.w).i64("height", r.h).i64("src_width", f.w).i64("src_height", f.h);
    out.raw("region", "[" + std::to_string(used.x) + "," + std::to_string(used.y) + "," + std::to_string(used.w) + "," +
                          std::to_string(used.h) + "]");
    out.i64("bytes", static_cast<long long>(r.bytes.size())).str("frame_hash", grid_id).raw("pointer", pointer_json());
    if (o.inline_b64) out.str("data_base64", base64(r.bytes));
    out.i64("ms", now_ms() - t0).str("backend", "x11");
    return out.done();
}

std::string Service::handle(const nj::Value& req) {
    std::string cmd = req.str("cmd");
    std::string reply;
    if (cmd == "ping") reply = nj::Out().boolean("ok", true).boolean("pong", true).str("version", kVersion).done();
    else if (cmd == "info") reply = info();
    else if (cmd == "windows") reply = windows();
    else if (cmd == "capture") reply = capture(req);
    else reply = error_json({"unknown_cmd", "commande inconnue: " + cmd});
    return with_id(req, reply);
}
