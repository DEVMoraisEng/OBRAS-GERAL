"""Mapa de Obras pelo programa novo (12/12/2026): no endereço novo, medLista/medSalvar/ocLista/ocSolicitacoes/
ocResponder vão ao Worker (POST /api/acao/<ação>) quando a chave está ligada (GET /api/acoes/ligadas). Chave
desligada, usarAntigo ou 401 = Apps Script como hoje; redirecionamento do Access = NAO_AUTORIZADO (fica na fila);
resposta do Worker nunca se repete no Apps Script. Fora do endereço novo nada muda. Navegador real (Chromium
headless), só o trecho do api() do mapa.js, tudo simulado por rota."""
import json
import re
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

RAIZ = Path(__file__).resolve().parent.parent
NOVO = "https://portal.moraisengenhariaeconstrucao.com/OBRAS-GERAL/"
ANTIGO = "https://devmoraiseng.github.io/OBRAS-GERAL/"
AS = "https://script.google.com/"


def trecho():
    s = (RAIZ / "mapa.js").read_text(encoding="utf-8")
    m = re.search(r"/\* ==== PROGRAMA NOVO.*?\n(?=/\* 03/12/26: leitura)", s, re.S)
    assert m, "trecho do programa novo não achado no mapa.js"
    return m.group(0)


class Srv:
    def __init__(self, ligadas=("medLista", "medSalvar", "ocResponder"), modo="ok"):
        self.ligadas, self.modo = list(ligadas), modo
        self.worker, self.apps, self.ligadas_lidas = [], [], 0

    def rota(self, route):
        req, u = route.request, route.request.url
        if u.endswith("/api/acoes/ligadas"):
            self.ligadas_lidas += 1
            assert req.headers.get("x-sessao") == "tok"
            return route.fulfill(status=200, json={"ok": True, "acoes": self.ligadas})
        if "/api/acao/" in u:
            corpo = json.loads(req.post_data)
            self.worker.append((u.rsplit("/", 1)[1], corpo, req.headers.get("x-sessao")))
            if self.modo == "antigo":
                return route.fulfill(status=200, json={"ok": False, "erro": "USAR_ANTIGO", "usarAntigo": True})
            if self.modo == "401":
                return route.fulfill(status=401, json={"erro": "NAO_AUTORIZADO"})
            if self.modo == "redir":
                return route.fulfill(status=302, headers={"location": "https://morais.cloudflareaccess.com/login"})
            if self.modo == "erro":
                return route.fulfill(status=500, json={"ok": False, "erro": "GRAVACAO_PARCIAL"})
            return route.fulfill(status=200, json={"ok": True, "via": "novo"})
        if u.startswith(AS):
            self.apps.append(json.loads(req.post_data))
            return route.fulfill(status=200, json={"ok": True, "via": "antigo"})
        if u.endswith("/vazio.html"):
            return route.fulfill(status=200, content_type="text/html", body="<!doctype html><html><body></body></html>")
        return route.fulfill(status=404, body="")


@pytest.fixture(scope="module")
def navegador():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def abrir(navegador, base, srv):
    ctx = navegador.new_context()
    pg = ctx.new_page()
    ctx.route("**/*", srv.rota)
    pg.goto(base + "vazio.html")
    pg.add_script_tag(content='const S={token:"tok"}; const API_ESCRITA="https://script.google.com/macros/s/x/exec";\n'
                      + trecho() + "\nwindow.api=api;")
    return ctx, pg


def chamar(pg, payload):
    return pg.evaluate("p => api(p)", payload)


def test_ligada_vai_ao_worker_sem_token_no_corpo_e_nao_repete(navegador):
    srv = Srv()
    ctx, pg = abrir(navegador, NOVO, srv)
    r = chamar(pg, {"action": "medSalvar", "setor": "JARDINS", "ref": "Q1L2", "status": "finalizada"})
    assert r == {"ok": True, "via": "novo"}
    r2 = chamar(pg, {"action": "medLista", "setor": "JARDINS"})
    assert r2["via"] == "novo"
    assert [w[0] for w in srv.worker] == ["medSalvar", "medLista"]
    assert all(w[2] == "tok" and "token" not in w[1] for w in srv.worker)
    assert srv.apps == [] and srv.ligadas_lidas == 1
    ctx.close()


def test_desligada_ou_fora_da_lista_vai_ao_apps_script(navegador):
    srv = Srv()
    ctx, pg = abrir(navegador, NOVO, srv)
    assert chamar(pg, {"action": "ocLista"})["via"] == "antigo"          # portada, chave desligada
    assert chamar(pg, {"action": "mapaBoot", "setor": "X"})["via"] == "antigo"  # não portada
    assert srv.worker == [] and [a["action"] for a in srv.apps] == ["ocLista", "mapaBoot"]
    assert all(a["token"] == "tok" for a in srv.apps)
    ctx.close()


@pytest.mark.parametrize("modo", ["antigo", "401"])
def test_usar_antigo_ou_401_segue_para_o_apps_script(navegador, modo):
    srv = Srv(modo=modo)
    ctx, pg = abrir(navegador, NOVO, srv)
    assert chamar(pg, {"action": "ocResponder", "oc_id": "x", "resposta": "SIM"})["via"] == "antigo"
    assert len(srv.worker) == 1 and len(srv.apps) == 1
    ctx.close()


def test_access_vencido_fica_na_fila_e_erro_do_worker_nao_repete(navegador):
    srv = Srv(modo="redir")
    ctx, pg = abrir(navegador, NOVO, srv)
    assert chamar(pg, {"action": "medSalvar", "setor": "J", "ref": "A", "status": "finalizada"}) == {"ok": False, "erro": "NAO_AUTORIZADO"}
    srv.modo = "erro"
    assert chamar(pg, {"action": "medSalvar", "setor": "J", "ref": "A", "status": "finalizada"})["erro"] == "GRAVACAO_PARCIAL"
    assert srv.apps == []
    ctx.close()


def test_lista_de_ligadas_que_falha_manda_tudo_ao_apps_script(navegador):
    srv = Srv()
    srv.rota_orig = srv.rota

    def rota(route):
        if route.request.url.endswith("/api/acoes/ligadas"):
            return route.fulfill(status=500, body="x")
        return srv.rota_orig(route)
    srv.rota = rota
    ctx, pg = abrir(navegador, NOVO, srv)
    assert chamar(pg, {"action": "medSalvar", "setor": "J", "ref": "A", "status": "finalizada"})["via"] == "antigo"
    assert srv.worker == []
    ctx.close()


def test_fora_do_endereco_novo_nada_muda(navegador):
    srv = Srv()
    ctx, pg = abrir(navegador, ANTIGO, srv)
    assert chamar(pg, {"action": "medSalvar", "setor": "J", "ref": "A", "status": "finalizada"})["via"] == "antigo"
    assert srv.worker == [] and srv.ligadas_lidas == 0
    ctx.close()


def test_vistoria_na_nuvem_tambem_vai_ao_worker_quando_ligada(navegador):
    srv = Srv(ligadas=("vistNuvemLista",))
    ctx, pg = abrir(navegador, NOVO, srv)
    assert chamar(pg, {"action": "vistNuvemLista", "vendaId": "x"})["via"] == "novo"
    assert chamar(pg, {"action": "vistNuvemSalvar", "vist": {}})["via"] == "antigo"
    ctx.close()
