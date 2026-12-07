#!/usr/bin/env python3
"""Publish the approved @casanolagoita Instagram posts at their dates.

Runs on GitHub Actions (see .github/workflows/publicar.yml). Standard library only.

Composio REST API v3.1, documented at
https://docs.composio.dev/reference/api-reference/tools/postToolsExecuteByToolSlug :
    POST https://backend.composio.dev/api/v3.1/tools/execute/{tool_slug}
    header  x-api-key: <COMPOSIO_API_KEY>
    body    {"connected_account_id": ..., "user_id": ..., "arguments": {...}, "version": "latest"}
The user_id is read at the start of each run from
    GET https://backend.composio.dev/api/v3.1/connected_accounts/{id}  -> field "user_id"
    200     {"data": {...}, "error": null, "successful": true, "log_id": "..."}

Usage:
    python publicar.py                  # publish the oldest due post (at most one)
    python publicar.py --dry-run        # create containers only, never publish
    python publicar.py --dry-run --post-id p3
"""

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API_BASE = "https://backend.composio.dev/api/v3.1/tools/execute/"
# Connected account lookup, documented at
# https://docs.composio.dev/reference/api-reference/connected-accounts/getConnectedAccountsByNanoid
# The docs mark `user_id` in that response as deprecated, so v3 is tried if v3.1 omits it.
ACCOUNT_URLS = (
    "https://backend.composio.dev/api/v3.1/connected_accounts/",
    "https://backend.composio.dev/api/v3/connected_accounts/",
)
CONNECTED_ACCOUNT_ID = "ca_FJX4h3ETlwqv"
IG_USER_ID = "29458372473816155"
RAW_BASE = "https://raw.githubusercontent.com/MatheusRebellato/casanolagoita-posts/main"
POSTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "posts.json")
REPO_DIR = os.path.dirname(os.path.abspath(__file__))
SAO_PAULO = timezone(timedelta(hours=-3))  # Brazil has no daylight saving time since 2019
RECENT_LIMIT = 10
PUBLISH_MAX_WAIT = 120

PUBLISHED = "publicado"


class PublishError(Exception):
    """Any failure. The script stops and exits non-zero."""


# ---------------------------------------------------------------- HTTP layer

class Http:
    """Thin urllib wrapper. Tests replace it with a fake."""

    def post_json(self, url, headers, body, timeout):
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        for k, v in headers.items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            # Only the body is reported; request headers (the key) never are.
            return e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise PublishError("Falha de rede ao chamar o Composio: %s" % getattr(e, "reason", e))

    def get_json(self, url, headers, timeout=30):
        req = urllib.request.Request(url, method="GET")
        for k, v in headers.items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise PublishError("Falha de rede ao chamar o Composio: %s" % getattr(e, "reason", e))

    def head(self, url, timeout=30):
        req = urllib.request.Request(url, method="HEAD")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            return e.code, ""
        except (urllib.error.URLError, OSError) as e:
            raise PublishError("Falha de rede ao conferir a imagem %s: %s" % (url, getattr(e, "reason", e)))


class Composio:
    def __init__(self, api_key, http=None):
        if not api_key:
            raise PublishError(
                "Falta o segredo COMPOSIO_API_KEY. Adicione em Settings > Secrets and variables > Actions.")
        self._api_key = api_key
        self.http = http or Http()
        self._user_id = None

    def user_id(self):
        """The user id that owns CONNECTED_ACCOUNT_ID, read once from the Composio API."""
        if self._user_id:
            return self._user_id
        headers = {"x-api-key": self._api_key}
        problems = []
        for base in ACCOUNT_URLS:
            status, text = self.http.get_json(base + CONNECTED_ACCOUNT_ID, headers)
            try:
                payload = json.loads(text) if text else {}
            except ValueError:
                payload = {}
            if status != 200:
                problems.append("%s: HTTP %s: %s" % (base, status, _error_message(payload)))
                continue
            value = payload.get("user_id") if isinstance(payload, dict) else None
            if isinstance(value, str) and value.strip():
                self._user_id = value.strip()
                return self._user_id
            problems.append("%s: resposta sem user_id" % base)
        raise PublishError(
            "Não consegui descobrir o user_id dono da conexão %s no Composio (%s)."
            % (CONNECTED_ACCOUNT_ID, "; ".join(problems)))

    def execute(self, slug, arguments, timeout=60):
        body = {
            "connected_account_id": CONNECTED_ACCOUNT_ID,
            "user_id": self.user_id(),
            "arguments": arguments,
            "version": "latest",
        }
        headers = {"x-api-key": self._api_key, "Content-Type": "application/json"}
        status, text = self.http.post_json(API_BASE + slug, headers, body, timeout)
        try:
            payload = json.loads(text) if text else {}
        except ValueError:
            raise PublishError("%s: resposta inválida do Composio (HTTP %s)." % (slug, status))
        if status != 200:
            raise PublishError("%s: HTTP %s: %s" % (slug, status, _error_message(payload)))
        if not payload.get("successful"):
            raise PublishError("%s falhou: %s" % (slug, _error_message(payload)))
        data = payload.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                pass
        return data


def _error_message(payload):
    err = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(err, dict):
        return err.get("message") or json.dumps(err, ensure_ascii=False)[:500]
    if err:
        return str(err)[:500]
    return json.dumps(payload, ensure_ascii=False)[:500]


def find_id(data):
    """Return the first "id" found in a tool response (breadth-first).

    The Composio docs only document `data` as an object, so the id may be at the
    top level or nested (for example under `data` or `response_data`).
    """
    queue = [data]
    while queue:
        item = queue.pop(0)
        if isinstance(item, dict):
            value = item.get("id")
            if isinstance(value, (str, int)) and str(value):
                return str(value)
            queue.extend(v for v in item.values() if isinstance(v, (dict, list)))
        elif isinstance(item, list):
            queue.extend(item)
    return None


def find_media_list(data):
    """Return the list of media dicts in a GET_IG_USER_MEDIA response."""
    queue = [data]
    while queue:
        item = queue.pop(0)
        if isinstance(item, list) and all(isinstance(x, dict) for x in item):
            if not item or any("id" in x for x in item):
                return item
        if isinstance(item, dict):
            queue.extend(v for v in item.values() if isinstance(v, (dict, list)))
    raise PublishError("Não consegui ler a lista de posts do Instagram na resposta do Composio.")


def find_permalink(data):
    queue = [data]
    while queue:
        item = queue.pop(0)
        if isinstance(item, dict):
            if isinstance(item.get("permalink"), str) and item["permalink"]:
                return item["permalink"]
            queue.extend(v for v in item.values() if isinstance(v, (dict, list)))
        elif isinstance(item, list):
            queue.extend(item)
    return None


# ---------------------------------------------------------------- pure logic

def parse_when(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise PublishError("Data sem fuso horário em posts.json: %s" % value)
    return dt


def due_posts(posts, now):
    """Posts whose date is now or past and not yet published, oldest first."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    due = [p for p in posts if p.get("status") != PUBLISHED and parse_when(p["quando"]) <= now]
    return sorted(due, key=lambda p: parse_when(p["quando"]))


def next_pending(posts):
    pending = [p for p in posts if p.get("status") != PUBLISHED]
    return min(pending, key=lambda p: parse_when(p["quando"])) if pending else None


def first_line(caption):
    for line in (caption or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def find_existing(media, post):
    """Return the media dict already on Instagram with the same caption first line."""
    target = first_line(post["legenda"])
    if not target:
        return None
    for m in media:
        if first_line(m.get("caption")) == target:
            return m
    return None


def image_urls(post):
    return ["%s/%s/%02d.jpg" % (RAW_BASE, post["id"], n) for n in range(1, int(post["slides"]) + 1)]


# ---------------------------------------------------------------- Instagram steps

def recent_media(client):
    data = client.execute("INSTAGRAM_GET_IG_USER_MEDIA", {
        "ig_user_id": IG_USER_ID,
        "limit": RECENT_LIMIT,
        "fields": "id,caption,timestamp,permalink",
    })
    return find_media_list(data)


def check_images(http, post):
    for url in image_urls(post):
        status, ctype = http.head(url)
        if status != 200 or "image/jpeg" not in (ctype or ""):
            raise PublishError("Imagem indisponível (HTTP %s, %s): %s" % (status, ctype or "sem tipo", url))


def create_containers(client, post):
    """Create the container(s). Returns (parent_creation_id, child_ids)."""
    urls = image_urls(post)
    if len(urls) == 1:
        data = client.execute("INSTAGRAM_POST_IG_USER_MEDIA", {
            "ig_user_id": IG_USER_ID,
            "image_url": urls[0],
            "caption": post["legenda"],
        })
        cid = find_id(data)
        if not cid:
            raise PublishError("O Composio não devolveu o id do container de %s." % post["id"])
        return cid, []
    children = []
    for url in urls:
        data = client.execute("INSTAGRAM_POST_IG_USER_MEDIA", {
            "ig_user_id": IG_USER_ID,
            "image_url": url,
            "is_carousel_item": True,
        })
        cid = find_id(data)
        if not cid:
            raise PublishError("O Composio não devolveu o id do container de %s." % url)
        children.append(cid)
    data = client.execute("INSTAGRAM_CREATE_CAROUSEL_CONTAINER", {
        "ig_user_id": IG_USER_ID,
        "children": children,
        "caption": post["legenda"],
    })
    parent = find_id(data)
    if not parent:
        raise PublishError("O Composio não devolveu o id do carrossel de %s." % post["id"])
    return parent, children


def publish(client, creation_id):
    data = client.execute("INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH", {
        "ig_user_id": IG_USER_ID,
        "creation_id": creation_id,
        "max_wait_seconds": PUBLISH_MAX_WAIT,
    }, timeout=PUBLISH_MAX_WAIT + 60)
    media_id = find_id(data)
    if not media_id:
        raise PublishError(
            "A publicação respondeu sem id. CONFIRA o Instagram antes de rodar de novo "
            "(a próxima rodada confere pela legenda e não posta duas vezes).")
    return media_id


def permalink_for(client, media_id, post):
    """Best effort: the post is already live, so a failure here must not stop the bookkeeping."""
    try:
        link = find_permalink(client.execute("INSTAGRAM_GET_IG_MEDIA", {
            "ig_media_id": media_id, "fields": "id,permalink"}))
        if link:
            return link
    except PublishError as e:
        print("Aviso: INSTAGRAM_GET_IG_MEDIA falhou (%s); procurando o link na lista." % e)
    try:
        existing = find_existing(recent_media(client), post)
        if existing and existing.get("permalink"):
            return existing["permalink"]
    except PublishError as e:
        print("Aviso: não consegui ler o link do post: %s" % e)
    return ""


# ---------------------------------------------------------------- repo bookkeeping

def load_posts(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_posts(path, posts):
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(posts, indent=2, ensure_ascii=False) + "\n")


def mark_published(path, posts, post_id, permalink, when):
    for p in posts:
        if p["id"] == post_id:
            p["status"] = PUBLISHED
            p["permalink"] = permalink
            p["publicado_em"] = when.astimezone(SAO_PAULO).isoformat(timespec="seconds")
    save_posts(path, posts)


def remove_images(post_id, repo_dir=REPO_DIR):
    if os.path.isdir(os.path.join(repo_dir, post_id)):
        subprocess.run(["git", "rm", "-r", "-q", "--", post_id], cwd=repo_dir, check=True)


def write_output(name, value):
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("%s=%s\n" % (name, value))


# ---------------------------------------------------------------- main flows

def run(client, posts_path, dry_run=False, post_id=None, now=None, repo_dir=REPO_DIR):
    now = now or datetime.now(timezone.utc)
    posts = load_posts(posts_path)

    if post_id:
        matches = [p for p in posts if p["id"] == post_id]
        if not matches:
            raise PublishError("Post %s não existe em posts.json." % post_id)
        post = matches[0]
        if post.get("status") == PUBLISHED:
            print("%s já está publicado: %s" % (post_id, post.get("permalink", "")))
            return 0
        if not dry_run and parse_when(post["quando"]) > now:
            raise PublishError("%s só pode sair em %s." % (post_id, post["quando"]))
    else:
        due = due_posts(posts, now)
        if due:
            post = due[0]
        elif dry_run:
            post = next_pending(posts)
            if not post:
                print("Todos os posts já foram publicados. Nada a testar.")
                return 0
            print("Nenhum post na data agora; testando o próximo: %s." % post["id"])
        else:
            print("Nenhum post na data agora. Nada a fazer.")
            return 0

    print("Post: %s - %s (%s, %s imagem(ns))" % (post["id"], post["titulo"], post["quando"], post["slides"]))
    print("Conta Composio %s, user_id %s." % (CONNECTED_ACCOUNT_ID, client.user_id()))

    existing = find_existing(recent_media(client), post)
    if existing:
        link = existing.get("permalink", "")
        if dry_run:
            print("[teste] Já está no Instagram (%s). Numa rodada real ele só seria marcado como publicado." % link)
            return 0
        print("Já está no Instagram: %s. Marcando como publicado, sem postar de novo." % link)
        mark_published(posts_path, posts, post["id"], link, now)
        remove_images(post["id"], repo_dir)
        write_output("published", post["id"])
        return 0

    check_images(client.http, post)
    creation_id, children = create_containers(client, post)
    if children:
        print("Containers das imagens: %s" % ", ".join(children))
    print("Container principal: %s" % creation_id)

    if dry_run:
        print("[teste] Plano: publicar o container %s com INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH. "
              "Nada foi publicado e nada mudou no repositório." % creation_id)
        print("[teste] Os containers não publicados expiram sozinhos em até 24 horas.")
        return 0

    media_id = publish(client, creation_id)
    print("Publicado. Id: %s" % media_id)
    link = permalink_for(client, media_id, post)
    print("Link: %s" % (link or "(não encontrado)"))
    mark_published(posts_path, posts, post["id"], link, datetime.now(timezone.utc))
    remove_images(post["id"], repo_dir)
    write_output("published", post["id"])
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Publica os posts aprovados da @casanolagoita.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Cria os containers e mostra o plano, sem publicar e sem mudar o repositório.")
    parser.add_argument("--post-id", default="", help="Post a usar (ex.: p3).")
    parser.add_argument("--posts-file", default=POSTS_FILE)
    args = parser.parse_args(argv)
    try:
        client = Composio(os.environ.get("COMPOSIO_API_KEY", "").strip())
        return run(client, args.posts_file, dry_run=args.dry_run, post_id=args.post_id.strip() or None)
    except PublishError as e:
        print("ERRO: %s" % e, file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:
        print("ERRO: comando git falhou: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
