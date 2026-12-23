// Mini JSON : suffisant pour le protocole de l'agent de vision (objets, tableaux, nombres, textes).
#pragma once
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <string>
#include <vector>

namespace nj {

struct Value {
    enum Type { Null, Bool, Num, Str, Arr, Obj } type = Null;
    bool b = false;
    double n = 0;
    std::string s;
    std::vector<Value> a;
    std::map<std::string, Value> o;

    const Value* get(const std::string& k) const {
        if (type != Obj) return nullptr;
        auto it = o.find(k);
        return it == o.end() ? nullptr : &it->second;
    }
    bool has(const std::string& k) const { return get(k) != nullptr; }
    std::string str(const std::string& k, const std::string& d = "") const {
        auto* v = get(k);
        return v && v->type == Str ? v->s : d;
    }
    double num(const std::string& k, double d = 0) const {
        auto* v = get(k);
        return v && v->type == Num ? v->n : d;
    }
    bool flag(const std::string& k, bool d = false) const {
        auto* v = get(k);
        return v && v->type == Bool ? v->b : d;
    }
};

inline std::string quote(const std::string& in) {
    std::string r = "\"";
    for (unsigned char c : in) {
        switch (c) {
            case '"': r += "\\\""; break;
            case '\\': r += "\\\\"; break;
            case '\n': r += "\\n"; break;
            case '\r': r += "\\r"; break;
            case '\t': r += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    snprintf(buf, sizeof buf, "\\u%04x", c);
                    r += buf;
                } else {
                    r += static_cast<char>(c);
                }
        }
    }
    return r + "\"";
}

class Parser {
public:
    explicit Parser(const std::string& t) : t_(t) {}
    bool parse(Value& out, std::string& err) {
        skip();
        if (!value(out, 0)) {
            err = err_;
            return false;
        }
        skip();
        if (p_ != t_.size()) {
            err = "données après la fin du JSON";
            return false;
        }
        return true;
    }

private:
    const std::string& t_;
    size_t p_ = 0;
    std::string err_;

    bool fail(const char* m) {
        err_ = m;
        return false;
    }
    void skip() {
        while (p_ < t_.size() && (t_[p_] == ' ' || t_[p_] == '\t' || t_[p_] == '\n' || t_[p_] == '\r')) ++p_;
    }
    bool lit(const char* word) {
        size_t n = std::char_traits<char>::length(word);
        if (t_.compare(p_, n, word) == 0) {
            p_ += n;
            return true;
        }
        return false;
    }
    bool value(Value& v, int depth) {
        if (depth > 16) return fail("JSON trop profond");
        skip();
        if (p_ >= t_.size()) return fail("fin inattendue");
        char c = t_[p_];
        if (c == '{') return object(v, depth);
        if (c == '[') return array(v, depth);
        if (c == '"') {
            v.type = Value::Str;
            return string(v.s);
        }
        if (lit("true")) { v.type = Value::Bool; v.b = true; return true; }
        if (lit("false")) { v.type = Value::Bool; v.b = false; return true; }
        if (lit("null")) { v.type = Value::Null; return true; }
        if (c == '-' || (c >= '0' && c <= '9')) {
            const char* start = t_.c_str() + p_;
            char* end = nullptr;
            double d = strtod(start, &end);
            if (end == start || !std::isfinite(d)) return fail("nombre invalide");
            p_ += static_cast<size_t>(end - start);
            v.type = Value::Num;
            v.n = d;
            return true;
        }
        return fail("valeur JSON invalide");
    }
    static void utf8(std::string& s, unsigned cp) {
        if (cp < 0x80) s += static_cast<char>(cp);
        else if (cp < 0x800) { s += static_cast<char>(0xC0 | (cp >> 6)); s += static_cast<char>(0x80 | (cp & 0x3F)); }
        else if (cp < 0x10000) {
            s += static_cast<char>(0xE0 | (cp >> 12));
            s += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
            s += static_cast<char>(0x80 | (cp & 0x3F));
        } else {
            s += static_cast<char>(0xF0 | (cp >> 18));
            s += static_cast<char>(0x80 | ((cp >> 12) & 0x3F));
            s += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
            s += static_cast<char>(0x80 | (cp & 0x3F));
        }
    }
    bool hex4(unsigned& out) {
        if (p_ + 4 > t_.size()) return false;
        out = 0;
        for (int i = 0; i < 4; ++i) {
            char c = t_[p_++];
            out <<= 4;
            if (c >= '0' && c <= '9') out |= static_cast<unsigned>(c - '0');
            else if (c >= 'a' && c <= 'f') out |= static_cast<unsigned>(c - 'a' + 10);
            else if (c >= 'A' && c <= 'F') out |= static_cast<unsigned>(c - 'A' + 10);
            else return false;
        }
        return true;
    }
    bool string(std::string& out) {
        ++p_;  // guillemet ouvrant
        out.clear();
        while (p_ < t_.size()) {
            char c = t_[p_++];
            if (c == '"') return true;
            if (static_cast<unsigned char>(c) < 0x20) return fail("caractère de contrôle dans un texte");
            if (c != '\\') { out += c; continue; }
            if (p_ >= t_.size()) break;
            char e = t_[p_++];
            switch (e) {
                case '"': out += '"'; break;
                case '\\': out += '\\'; break;
                case '/': out += '/'; break;
                case 'b': out += '\b'; break;
                case 'f': out += '\f'; break;
                case 'n': out += '\n'; break;
                case 'r': out += '\r'; break;
                case 't': out += '\t'; break;
                case 'u': {
                    unsigned cp = 0;
                    if (!hex4(cp)) return fail("séquence \\u invalide");
                    if (cp >= 0xD800 && cp <= 0xDBFF && p_ + 1 < t_.size() && t_[p_] == '\\' && t_[p_ + 1] == 'u') {
                        p_ += 2;
                        unsigned lo = 0;
                        if (!hex4(lo) || lo < 0xDC00 || lo > 0xDFFF) return fail("paire de substitution invalide");
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    }
                    utf8(out, cp);
                    break;
                }
                default: return fail("échappement invalide");
            }
        }
        return fail("texte non terminé");
    }
    bool array(Value& v, int depth) {
        v.type = Value::Arr;
        ++p_;
        skip();
        if (p_ < t_.size() && t_[p_] == ']') { ++p_; return true; }
        for (;;) {
            Value item;
            if (!value(item, depth + 1)) return false;
            v.a.push_back(std::move(item));
            skip();
            if (p_ >= t_.size()) return fail("tableau non terminé");
            if (t_[p_] == ',') { ++p_; continue; }
            if (t_[p_] == ']') { ++p_; return true; }
            return fail("tableau invalide");
        }
    }
    bool object(Value& v, int depth) {
        v.type = Value::Obj;
        ++p_;
        skip();
        if (p_ < t_.size() && t_[p_] == '}') { ++p_; return true; }
        for (;;) {
            skip();
            if (p_ >= t_.size() || t_[p_] != '"') return fail("clé attendue");
            std::string key;
            if (!string(key)) return false;
            skip();
            if (p_ >= t_.size() || t_[p_] != ':') return fail("':' attendu");
            ++p_;
            Value item;
            if (!value(item, depth + 1)) return false;
            v.o[key] = std::move(item);
            skip();
            if (p_ >= t_.size()) return fail("objet non terminé");
            if (t_[p_] == ',') { ++p_; continue; }
            if (t_[p_] == '}') { ++p_; return true; }
            return fail("objet invalide");
        }
    }
};

inline bool parse(const std::string& text, Value& out, std::string& err) {
    Parser p(text);
    return p.parse(out, err);
}

// Construction d'un objet JSON plat (les valeurs imbriquées passent par raw()).
class Out {
public:
    Out& str(const std::string& k, const std::string& v) { key(k); s_ += quote(v); return *this; }
    Out& num(const std::string& k, double v) {
        key(k);
        char buf[48];
        snprintf(buf, sizeof buf, "%.6g", v);
        s_ += buf;
        return *this;
    }
    Out& i64(const std::string& k, long long v) { key(k); s_ += std::to_string(v); return *this; }
    Out& boolean(const std::string& k, bool v) { key(k); s_ += v ? "true" : "false"; return *this; }
    Out& raw(const std::string& k, const std::string& json) { key(k); s_ += json; return *this; }
    std::string done() const { return s_ + "}"; }

private:
    std::string s_ = "{";
    bool first_ = true;
    void key(const std::string& k) {
        if (!first_) s_ += ',';
        first_ = false;
        s_ += quote(k) + ":";
    }
};

}  // namespace nj
