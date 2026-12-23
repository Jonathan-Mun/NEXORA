#include "server.hpp"

#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <vector>

#include "frame.hpp"

namespace {
volatile sig_atomic_t g_stop = 0;
void on_signal(int) { g_stop = 1; }

using Clock = std::chrono::steady_clock;
constexpr size_t kMaxLine = 64 * 1024;
constexpr size_t kMaxOut = 64u << 20;
constexpr size_t kMaxClients = 16;

long long epoch_ms() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
}

struct Client {
    int fd = -1;
    std::string in, out;
    size_t off = 0;
    bool dead = false;
};

struct Watch {
    bool active = false;
    int owner = -1;
    int id = 0, seq = 0, captured = 0, emitted = 0;
    double fps = 4, threshold = 0.01;
    CapOpts opts;
    Clock::time_point next, end;
    std::vector<uint8_t> prev;
    bool has_prev = false;
};

int listen_unix(const std::string& path, std::string& err) {
    sockaddr_un sa{};
    sa.sun_family = AF_UNIX;
    if (path.size() >= sizeof sa.sun_path) {
        err = "chemin du socket trop long";
        return -1;
    }
    memcpy(sa.sun_path, path.c_str(), path.size() + 1);
    int probe = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (probe >= 0) {
        bool alive = connect(probe, reinterpret_cast<sockaddr*>(&sa), sizeof sa) == 0;
        close(probe);
        if (alive) {
            err = "un agent de vision tourne déjà sur " + path;
            return -1;
        }
    }
    struct stat st;
    if (lstat(path.c_str(), &st) == 0) {
        if (!S_ISSOCK(st.st_mode) || st.st_uid != geteuid()) {
            err = path + " existe et n'est pas un socket qui vous appartient";
            return -1;
        }
        unlink(path.c_str());  // reste d'un arrêt brutal
    }
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) {
        err = std::string("socket: ") + strerror(errno);
        return -1;
    }
    mode_t old = umask(0177);  // le socket naît déjà en 0600 : pas de fenêtre où il serait ouvert
    int rc = bind(fd, reinterpret_cast<sockaddr*>(&sa), sizeof sa);
    umask(old);
    if (rc != 0 || chmod(path.c_str(), 0600) != 0 || listen(fd, 8) != 0) {
        err = std::string("bind/listen: ") + strerror(errno);
        close(fd);
        return -1;
    }
    return fd;
}

class Server {
public:
    explicit Server(Service& s) : svc_(s) {}

    int run(const std::string& path) {
        std::string err;
        int lfd = listen_unix(path, err);
        if (lfd < 0) {
            fprintf(stderr, "nexora-vision: %s\n", err.c_str());
            return 1;
        }
        struct sigaction sa{};
        sa.sa_handler = on_signal;  // sans SA_RESTART : poll() est interrompu et la boucle se termine
        sigaction(SIGINT, &sa, nullptr);
        sigaction(SIGTERM, &sa, nullptr);
        signal(SIGPIPE, SIG_IGN);
        fprintf(stderr, "nexora-vision: à l'écoute sur %s (captures dans %s)\n", path.c_str(), svc_.dir().c_str());

        while (!g_stop) {
            std::vector<pollfd> pf;
            pf.push_back({lfd, POLLIN, 0});
            for (auto& c : clients_) pf.push_back({c.fd, static_cast<short>(POLLIN | (c.off < c.out.size() ? POLLOUT : 0)), 0});
            int timeout = 1000;
            if (w_.active) {
                auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(w_.next - Clock::now()).count();
                timeout = static_cast<int>(std::clamp<long long>(ms, 0, 1000));
            }
            int r = poll(pf.data(), pf.size(), timeout);
            if (r < 0 && errno != EINTR) break;
            if (r > 0) {
                if (pf[0].revents & POLLIN) accept_clients(lfd);
                for (size_t i = 1; i < pf.size(); ++i) {
                    Client* c = find(pf[i].fd);
                    if (!c || pf[i].revents == 0) continue;
                    if (pf[i].revents & POLLIN) read_client(*c);
                    if (pf[i].revents & (POLLERR | POLLNVAL)) c->dead = true;
                    if ((pf[i].revents & POLLHUP) && !(pf[i].revents & POLLIN)) c->dead = true;
                    if (pf[i].revents & POLLOUT) flush(*c);
                }
            }
            if (w_.active) tick();
            for (auto& c : clients_) flush(c);
            reap();
        }
        if (w_.active) end_watch("shutdown", "");
        for (auto& c : clients_) {
            flush(c);
            close(c.fd);
        }
        close(lfd);
        unlink(path.c_str());
        return 0;
    }

private:
    Service& svc_;
    std::vector<Client> clients_;
    Watch w_;
    int next_watch_ = 1;

    Client* find(int fd) {
        for (auto& c : clients_)
            if (c.fd == fd) return &c;
        return nullptr;
    }

    void accept_clients(int lfd) {
        for (;;) {
            int fd = accept4(lfd, nullptr, nullptr, SOCK_NONBLOCK | SOCK_CLOEXEC);
            if (fd < 0) return;
            ucred cred{};
            socklen_t len = sizeof cred;
            if (clients_.size() >= kMaxClients || getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &cred, &len) != 0 ||
                cred.uid != geteuid()) {
                close(fd);  // seul le propriétaire de la session peut parler à l'agent
                continue;
            }
            Client c;
            c.fd = fd;
            clients_.push_back(std::move(c));
        }
    }

    void send_line(Client& c, const std::string& line) {
        if (c.dead) return;
        if (c.out.size() - c.off + line.size() + 1 > kMaxOut) {
            c.dead = true;  // client trop lent : on le coupe plutôt que d'enfler en mémoire
            return;
        }
        c.out += line;
        c.out += '\n';
    }

    void broadcast(const std::string& line) {
        for (auto& c : clients_) send_line(c, line);
    }

    void flush(Client& c) {
        while (!c.dead && c.off < c.out.size()) {
            ssize_t n = send(c.fd, c.out.data() + c.off, c.out.size() - c.off, MSG_NOSIGNAL);
            if (n > 0) c.off += static_cast<size_t>(n);
            else if (n < 0 && errno == EINTR) continue;
            else if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return;
            else c.dead = true;
        }
        if (c.off >= c.out.size()) {
            c.out.clear();
            c.off = 0;
        }
    }

    void read_client(Client& c) {
        char buf[4096];
        for (;;) {
            ssize_t n = recv(c.fd, buf, sizeof buf, 0);
            if (n > 0) {
                c.in.append(buf, static_cast<size_t>(n));
                if (c.in.size() > kMaxLine && c.in.find('\n') == std::string::npos) {
                    c.dead = true;
                    return;
                }
                continue;
            }
            if (n == 0) c.dead = true;
            else if (errno == EINTR) continue;
            break;
        }
        size_t pos;
        while ((pos = c.in.find('\n')) != std::string::npos) {
            std::string line = c.in.substr(0, pos);
            c.in.erase(0, pos + 1);
            if (!line.empty() && !c.dead) on_line(c, line);
        }
    }

    void reap() {
        for (auto& c : clients_) {
            if (!c.dead) continue;
            if (w_.active && w_.owner == c.fd) end_watch("client_gone", "");
            close(c.fd);
            c.fd = -1;
        }
        clients_.erase(std::remove_if(clients_.begin(), clients_.end(), [](const Client& c) { return c.fd < 0; }), clients_.end());
    }

    void on_line(Client& c, const std::string& line) {
        nj::Value req;
        std::string perr;
        if (!nj::parse(line, req, perr) || req.type != nj::Value::Obj) {
            send_line(c, Service::error_json({"bad_json", perr.empty() ? "objet JSON attendu" : perr}));
            return;
        }
        std::string cmd = req.str("cmd"), reply;
        if (cmd == "watch") reply = Service::with_id(req, start_watch(c, req));
        else if (cmd == "stop") reply = Service::with_id(req, stop_watch());
        else if (cmd == "status") reply = Service::with_id(req, status());
        else reply = svc_.handle(req);
        if (!reply.empty()) send_line(c, reply);  // start_watch a déjà envoyé sa réponse lui-même
    }

    // ---------- Surveillance continue ----------
    std::string start_watch(Client& c, const nj::Value& req) {
        if (w_.active) return Service::error_json({"watch_active", "une surveillance est déjà en cours"});
        Err e;
        CapOpts o;
        if (!svc_.parse_opts(req, o, e) || !svc_.can_watch(e)) return Service::error_json(e);
        if (o.out.size()) return Service::error_json({"bad_request", "out n'est pas disponible pour watch"});
        o.max_side = req.has("max_side") ? o.max_side : 960;  // images plus légères par défaut en continu
        w_ = Watch();
        w_.active = true;
        w_.owner = c.fd;
        w_.id = next_watch_++;
        w_.fps = std::clamp(req.num("fps", 4), 1.0, 5.0);  // plafond dur : 5 images/s
        double secs = std::clamp(req.num("seconds", 10), 1.0, 60.0);
        w_.threshold = std::clamp(req.num("threshold", 0.01), 0.0, 1.0);
        w_.opts = o;
        w_.next = Clock::now();
        w_.end = w_.next + std::chrono::milliseconds(static_cast<long long>(secs * 1000));
        std::string reply = nj::Out().boolean("ok", true).i64("watch_id", w_.id).num("fps", w_.fps).num("seconds", secs)
                                .num("threshold", w_.threshold).str("path", svc_.dir() + "/watch-latest.png").done();
        // La réponse part avant l'événement : on l'insère tout de suite dans la file du client.
        send_line(c, Service::with_id(req, reply));
        broadcast(nj::Out().str("event", "vision_state").boolean("active", true).i64("watch_id", w_.id)
                      .num("fps", w_.fps).num("seconds", secs).done());
        return "";  // déjà envoyé
    }

    std::string stop_watch() {
        if (!w_.active) return nj::Out().boolean("ok", true).boolean("watching", false).done();
        end_watch("stopped", "");
        return nj::Out().boolean("ok", true).boolean("watching", false).done();
    }

    std::string status() {
        nj::Out o;
        o.boolean("ok", true).boolean("watching", w_.active);
        if (w_.active) {
            double left = std::chrono::duration<double>(w_.end - Clock::now()).count();
            o.i64("watch_id", w_.id).num("fps", w_.fps).num("remaining_s", std::max(0.0, left)).i64("emitted", w_.emitted);
        }
        return o.done();
    }

    void end_watch(const std::string& reason, const std::string& detail) {
        if (!w_.active) return;
        nj::Out ev;
        ev.str("event", "watch_end").i64("watch_id", w_.id).str("reason", reason).i64("captured", w_.captured).i64("emitted", w_.emitted);
        if (!detail.empty()) ev.str("detail", detail);
        if (Client* o = find(w_.owner)) send_line(*o, ev.done());
        w_.active = false;
        broadcast(nj::Out().str("event", "vision_state").boolean("active", false).i64("watch_id", w_.id).str("reason", reason).done());
    }

    void tick() {
        auto now = Clock::now();
        if (now >= w_.end) {
            end_watch("duration", "");
            return;
        }
        if (now < w_.next) return;
        auto interval = std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(1.0 / w_.fps));
        w_.next += interval;
        if (w_.next < now) w_.next = now + interval;  // en retard : on saute, jamais de rafale de rattrapage

        Frame f;
        Rect used;
        Err e;
        if (!svc_.grab(w_.opts, f, used, e)) {
            end_watch("capture_failed", e.msg);
            return;
        }
        ++w_.captured;
        auto grid = luma_grid(f);
        double ratio = w_.has_prev ? changed_ratio(w_.prev, grid) : 1.0;
        if (w_.has_prev && ratio < w_.threshold) return;  // écran inchangé : rien n'est encodé ni envoyé
        w_.prev = grid;
        w_.has_prev = true;
        Rendered r;
        std::string path = svc_.dir() + "/watch-latest.png";
        if (!svc_.render(f, w_.opts, r, e) || !svc_.store(path, r.bytes, e)) {
            end_watch("encode_failed", e.msg);
            return;
        }
        ++w_.emitted;
        ++w_.seq;
        if (Client* o = find(w_.owner)) {
            send_line(*o, nj::Out().str("event", "frame").i64("watch_id", w_.id).i64("seq", w_.seq).str("path", path)
                              .str("mime", r.mime).i64("width", r.w).i64("height", r.h).num("changed", ratio)
                              .str("frame_hash", grid_hash(grid)).i64("ts_ms", epoch_ms()).done());
        }
    }
};
}  // namespace

int run_server(Service& svc, const std::string& sock_path) {
    Server s(svc);
    return s.run(sock_path);
}
