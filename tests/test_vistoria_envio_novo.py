"""Vistoria do Mapa de Obras pelo envio novo do Worker (11/12/2026): no endereço novo o PDF vai por
POST /api/upload/iniciar -> PUT no Storage -> POST /api/upload/concluir, sem Apps Script. Chave desligada (404
usarAntigo), recusa ou servidor sem a troca dos PDFs anteriores (sem o eco substituir:true) -> vistoriaEnviar como
hoje. A fila do aparelho (IndexedDB) só perde o envio quando o servidor confirma; o PUT não se repete depois de
subir. Navegador real (Chromium headless), tudo simulado por rota, sem rede externa."""
import json
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

RAIZ = Path(__file__).resolve().parent.parent
NOVO = "https://portal.moraisengenhariaeconstrucao.com/OBRAS-GERAL/"
ANTIGO = "https://devmoraiseng.github.io/OBRAS-GERAL/"
STORAGE = "https://banco.supabase.co/storage/v1/object/upload/sign/anexos/"
PDF = b"%PDF-1.4 teste " + b"x" * 300


class Servidor:
    """Worker + Storage de mentira. modo_iniciar: ok | desligado | 401 | 500 | queda | eco (ok com substituir:true)."""
    def __init__(self):
        self.modo_iniciar = "ok"
        self.reenviar = True          # chave vistoriaReenviar ligada
        self.concluir_falhas = []     # status a devolver antes do 200
        self.iniciados, self.puts, self.concluidos = [], [], []

    def rota(self, route):
        req = route.request
        url = req.url
        if url.endswith("/api/upload/iniciar"):
            corpo = json.loads(req.post_data)
            self.iniciados.append(corpo)
            m = self.modo_iniciar
            if m == "queda":
                return route.abort()
            if m == "desligado":
                return route.fulfill(status=404, json={"ok": False, "erro": "UPLOAD_DESLIGADO", "usarAntigo": True})
            if m in ("401", "500"):
                return route.fulfill(status=int(m), json={"ok": False, "erro": "X"})
            r = {"ok": True, "upload_id": "11111111-2222-3333-4444-%012d" % len(self.iniciados),
                 "url": STORAGE + "x/up-%d.pdf?token=t" % len(self.iniciados), "metodo": "PUT", "expira_em_s": 7200}
            if m == "eco" and corpo.get("substituir"):
                r["substituir"] = True
            return route.fulfill(status=200, json=r)
        if url.endswith("/api/acoes/ligadas"):
            return route.fulfill(status=200, json={"ok": True, "acoes": ["upload"] + (["vistoriaReenviar"] if self.reenviar else [])})
        if url.endswith("/api/upload/concluir"):
            self.concluidos.append(json.loads(req.post_data))
            if self.concluir_falhas:
                return route.fulfill(status=self.concluir_falhas.pop(0), json={"ok": False, "erro": "ARQUIVO_NAO_CHEGOU"})
            return route.fulfill(status=200, json={"ok": True, "enfileirado": True, "nome": "x.pdf"})
        if url.startswith(STORAGE) and req.method == "PUT":
            self.puts.append(len(req.post_data_buffer or b""))
            return route.fulfill(status=200, json={"Key": "anexos/x"})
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
    vist = (RAIZ / "vistoria.js").read_bytes()

    def tudo(route):
        u = route.request.url
        if u.startswith(base) and u.endswith("/vazio.html"):
            return route.fulfill(status=200, content_type="text/html", body="<!doctype html><html><body></body></html>")
        if u.startswith(base) and u.endswith("/vistoria.js"):
            return route.fulfill(status=200, content_type="application/javascript; charset=utf-8", body=vist)
        return srv.rota(route)

    ctx.route("**/*", tudo)
    pg.goto(base + "vazio.html")
    pg.add_script_tag(url=base + "vistoria.js")
    pg.wait_for_function("!!window.Vistoria")
    return ctx, pg


SEMEAR = """async ([envio, tam]) => {
  const d = await new Promise((ok, er) => { const r = indexedDB.open('morais_vistorias', 1);
    r.onupgradeneeded = () => ['vist','envios','pdfs'].forEach(n => r.result.objectStoreNames.contains(n) || r.result.createObjectStore(n, {keyPath:'id'}));
    r.onsuccess = () => ok(r.result); r.onerror = () => er(r.error); });
  const put = (st, o) => new Promise((ok, er) => { const t = d.transaction(st, 'readwrite'); t.objectStore(st).put(o); t.oncomplete = ok; t.onerror = er; });
  await put('vist', {id: envio.vistId, vendaId: envio.vendaId, status: 'enviando', itens: [], dados: {}});
  await put('pdfs', {id: envio.pdfId, vendaId: envio.vendaId, vistId: envio.vistId, nome: envio.filename, blob: new Blob([new Uint8Array(tam)], {type:'application/pdf'}), enviado: false});
  await put('envios', envio);
  d.close();
}"""

SINC = """async () => {
  window.CHAMADAS = window.CHAMADAS || [];
  const api = async (p) => { window.CHAMADAS.push(p); return p.action === 'vistoriaEnviar' ? {ok: true} : {ok: false, erro: 'BACKEND_OCUPADO'}; };
  await Vistoria.sincronizar({api, toast: () => {}, sessao: {token: 'tk-teste', login: 'eng'}});
  const d = await new Promise(ok => { const r = indexedDB.open('morais_vistorias', 1); r.onsuccess = () => ok(r.result); });
  const lst = await new Promise(ok => { const q = d.transaction('envios').objectStore('envios').getAll(); q.onsuccess = () => ok(q.result); });
  d.close();
  return {fila: lst, apps: window.CHAMADAS.filter(c => c.action === 'vistoriaEnviar')};
}"""


def envio(**kw):
    e = {"id": "e_p1", "pdfId": "p1", "vistId": "v1", "vendaId": "a" * 32, "tipo": "completo",
         "filename": "VISTORIA RUA A CS 1 - COMPLETO - 10-12-2026.pdf", "substituir": ["VISTORIA RUA A CS 1 - COMPLETO - 10-12-2026.pdf"],
         "anteriores": [], "lote": ["VISTORIA RUA A CS 1 - COMPLETO - 10-12-2026.pdf", "VISTORIA RUA A CS 1 - PINTOR - 10-12-2026.pdf"],
         "opId": "vist_p1_x", "criadoEm": "2026-12-11T10:00:00Z"}
    e.update(kw)
    return {k: v for k, v in e.items() if v is not None}


def rodar(navegador, base, srv, en, vezes=1):
    ctx, pg = abrir(navegador, base, srv)
    try:
        pg.evaluate(SEMEAR, [en, len(PDF)])
        r = None
        for _ in range(vezes):
            r = pg.evaluate(SINC)
        return r
    finally:
        ctx.close()


def test_chave_ligada_vai_pelo_worker_sem_apps_script(navegador):
    srv = Servidor()
    r = rodar(navegador, NOVO, srv, envio())
    assert r["fila"] == [] and r["apps"] == []
    assert len(srv.iniciados) == 1 and srv.puts == [len(PDF)] and len(srv.concluidos) == 1
    i = srv.iniciados[0]
    assert i["apelido"] == "vendas" and i["coluna"] == "VISTORIA - RELATÓRIO COMPLETO" and i["tamanho"] == len(PDF)
    assert "substituir" not in i, "primeira geração não troca nada"


def test_prestador_vai_para_a_coluna_por_prestador(navegador):
    srv = Servidor()
    rodar(navegador, NOVO, srv, envio(tipo="prestador", filename="VISTORIA RUA A CS 1 - PINTOR - 10-12-2026.pdf"))
    assert srv.iniciados[0]["coluna"] == "VISTORIA - POR PRESTADOR"


def test_chave_desligada_continua_no_apps_script(navegador):
    srv = Servidor(); srv.modo_iniciar = "desligado"
    r = rodar(navegador, NOVO, srv, envio())
    assert r["fila"] == [] and len(r["apps"]) == 1 and srv.puts == []
    # 14/12 (d32383f): o Apps Script recebe o mesmo "substituir" do caminho novo (só a geração anterior, nunca os
    # irmãos do lote); na primeira geração não troca nada
    assert r["apps"][0]["substituir"] == [], "primeira geração não troca nada no Apps Script"


def test_endereco_antigo_nem_tenta_o_worker(navegador):
    srv = Servidor()
    r = rodar(navegador, ANTIGO, srv, envio())
    assert srv.iniciados == [] and len(r["apps"]) == 1 and r["fila"] == []


def test_envio_antigo_da_fila_sem_lote_vai_pelo_apps_script(navegador):
    srv = Servidor()
    r = rodar(navegador, NOVO, srv, envio(anteriores=None, lote=None))
    assert srv.iniciados == [] and len(r["apps"]) == 1


def test_troca_dos_anteriores_so_com_o_eco_do_servidor(navegador):
    ant = ["VISTORIA RUA A CS 1 - COMPLETO - 01-12-2026.pdf", "VISTORIA RUA A CS 1 - PINTOR - 10-12-2026.pdf"]
    srv = Servidor()                                     # servidor sem a 0027: não ecoa
    r = rodar(navegador, NOVO, srv, envio(anteriores=ant))
    assert len(r["apps"]) == 1 and srv.puts == [] and r["fila"] == []
    srv = Servidor(); srv.modo_iniciar = "eco"
    r = rodar(navegador, NOVO, srv, envio(anteriores=ant))
    assert r["apps"] == [] and r["fila"] == [] and srv.puts == [len(PDF)]
    # o próprio nome e o antigo do completo; nunca o irmão do lote (PINTOR de hoje acabou de subir)
    assert srv.iniciados[0]["substituir"] == ["VISTORIA RUA A CS 1 - COMPLETO - 01-12-2026.pdf", envio()["filename"]]


def test_sem_internet_fica_na_fila_e_sobe_depois(navegador):
    srv = Servidor(); srv.modo_iniciar = "queda"
    ctx, pg = abrir(navegador, NOVO, srv)
    try:
        pg.evaluate(SEMEAR, [envio(), len(PDF)])
        r = pg.evaluate(SINC)
        assert len(r["fila"]) == 1 and r["apps"] == [], "queda de rede não perde nem desvia"
        srv.modo_iniciar = "ok"
        r = pg.evaluate(SINC)
        assert r["fila"] == [] and r["apps"] == [] and srv.puts == [len(PDF)]
    finally:
        ctx.close()


def test_concluir_que_falha_nao_repete_o_put(navegador):
    srv = Servidor(); srv.concluir_falhas = [503]
    ctx, pg = abrir(navegador, NOVO, srv)
    try:
        pg.evaluate(SEMEAR, [envio(), len(PDF)])
        r = pg.evaluate(SINC)
        assert len(r["fila"]) == 1 and r["fila"][0]["up"]["subiu"] is True and r["apps"] == []
        r = pg.evaluate(SINC)
        assert r["fila"] == [] and srv.puts == [len(PDF)] and len(srv.iniciados) == 1 and len(srv.concluidos) == 2
    finally:
        ctx.close()


def test_arquivo_que_nao_chegou_sobe_de_novo(navegador):
    srv = Servidor(); srv.concluir_falhas = [409]
    ctx, pg = abrir(navegador, NOVO, srv)
    try:
        pg.evaluate(SEMEAR, [envio(), len(PDF)])
        pg.evaluate(SINC)
        r = pg.evaluate(SINC)
        assert r["fila"] == [] and srv.puts == [len(PDF), len(PDF)] and len(srv.iniciados) == 1
    finally:
        ctx.close()


def test_login_vencido_guarda_e_nao_desvia(navegador):
    srv = Servidor(); srv.modo_iniciar = "401"
    r = rodar(navegador, NOVO, srv, envio())
    assert len(r["fila"]) == 1 and r["fila"][0]["erro"] == "NAO_AUTORIZADO" and r["apps"] == []


def test_worker_fora_do_ar_tenta_depois_e_desiste_para_o_apps_script(navegador):
    srv = Servidor(); srv.modo_iniciar = "500"
    ctx, pg = abrir(navegador, NOVO, srv)
    try:
        pg.evaluate(SEMEAR, [envio(), len(PDF)])
        for _ in range(3):
            r = pg.evaluate(SINC)
            assert len(r["fila"]) == 1 and r["apps"] == []
        r = pg.evaluate(SINC)                      # 4ª falha antes de subir: vai pelo Apps Script
        assert r["fila"] == [] and len(r["apps"]) == 1 and srv.puts == []
    finally:
        ctx.close()


# 15/12: "Enviar o que falta" (recuperarPdfs) pelo programa novo. O PDF está no aparelho, já marcado como enviado,
# mas não está na casa. O caminho novo sobe sem "substituir"; desligado, vai pelo Apps Script como antes.
RECUPERAR = """async (modo) => {
  window.CHAMADAS = [];
  let naCasa = [];
  const api = async (p) => { window.CHAMADAS.push(p);
    if (p.action === 'vistoriaArquivos') return {ok: true, completo: naCasa.slice(), prestador: []};
    if (p.action === 'vistoriaEnviar') { naCasa.push({nome: p.filename, url: 'u'}); return {ok: true}; }
    return {ok: false, erro: 'BACKEND_OCUPADO'}; };
  /* o Worker (0089) conta como salvo o PDF que o /api/upload concluiu e a fila ainda não levou ao Notion */
  const f0 = window.fetch; window.fetch = async (u, o) => { const r = await f0(u, o);
    if (String(u).endsWith('/api/upload/concluir') && r.ok) naCasa.push({nome: 'VISTORIA RUA A CS 1 - COMPLETO - 10-12-2026.pdf', url: ''});
    return r; };
  await Vistoria.sincronizar({api, toast: () => {}, sessao: {token: 'tk-teste', login: 'eng'}});
  const d = await new Promise(ok => { const r = indexedDB.open('morais_vistorias', 1); r.onsuccess = () => ok(r.result); });
  const pdfs = await new Promise(ok => { const q = d.transaction('pdfs').objectStore('pdfs').getAll(); q.onsuccess = () => ok(q.result); });
  d.close();
  return {apps: window.CHAMADAS.filter(c => c.action === 'vistoriaEnviar').length, pdfs: pdfs.map(p => ({conferido: !!p.conferido, blob: !!p.blob}))};
}"""


def recuperar(navegador, srv):
    ctx, pg = abrir(navegador, NOVO, srv)
    try:
        e = envio()
        pg.evaluate(SEMEAR.replace("enviado: false", "enviado: true"), [e, len(PDF)])
        pg.evaluate("async () => { const d = await new Promise(ok => { const r = indexedDB.open('morais_vistorias', 1); r.onsuccess = () => ok(r.result); });"
                    " await new Promise(ok => { const t = d.transaction('envios', 'readwrite'); t.objectStore('envios').clear(); t.oncomplete = ok; }); d.close(); }")
        pg.evaluate("localStorage.setItem('morais_sessao', JSON.stringify({token: 'tk-teste'}))")
        return pg.evaluate(RECUPERAR, "x")
    finally:
        ctx.close()


def test_enviar_o_que_falta_pelo_caminho_novo_sem_substituir(navegador):
    srv = Servidor()
    r = recuperar(navegador, srv)
    assert len(srv.iniciados) == 1 and srv.puts == [len(PDF)] and len(srv.concluidos) == 1
    assert "substituir" not in srv.iniciados[0]
    assert r["apps"] == 0, "nada pelo Apps Script"
    assert r["pdfs"] == [{"conferido": True, "blob": True}], "conferido na casa e o PDF continua no aparelho"


def test_enviar_o_que_falta_arquivo_subiu_sem_concluir_nao_vai_ao_apps_script(navegador):
    srv = Servidor(); srv.concluir_falhas = [500, 500, 500, 500]
    r = recuperar(navegador, srv)
    assert srv.puts == [len(PDF)], "sobe uma vez só"
    assert r["apps"] == 0, "subiu e não concluiu: não manda em dobro pelo Apps Script"
    assert r["pdfs"] == [{"conferido": False, "blob": True}]


def test_enviar_o_que_falta_desligado_vai_pelo_apps_script(navegador):
    srv = Servidor(); srv.modo_iniciar = "desligado"
    r = recuperar(navegador, srv)
    assert r["apps"] == 1 and srv.puts == []
    assert r["pdfs"] == [{"conferido": True, "blob": True}]


def test_enviar_o_que_falta_chave_desligada_fica_no_apps_script(navegador):
    srv = Servidor(); srv.reenviar = False
    r = recuperar(navegador, srv)
    assert r["apps"] == 1 and srv.iniciados == [] and srv.puts == []
