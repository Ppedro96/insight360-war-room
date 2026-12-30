"""Como um job do War Room aparece pro cliente MCP. Fica aqui, e não no servidor MCP, porque o runner carrega este
arquivo a cada chamada (status --texto): mudar a apresentação não exige reiniciar o Claude Desktop."""
import json
from pathlib import Path

from . import placar

JOBS = Path.home() / ".local/state/openclaw-delegate"
MAX_TXT = 20000
PAPEL = {"fable": "encerra impasse: entra sozinho quando a roda trava", "opencode": "só texto mecânico, sempre sozinho"}


def roster(ag):
    txt = {True: "logada", False: "SEM LOGIN", None: "login não conferido"}
    on = [f'- {a["key"]}: {a.get("model", "?")}, {txt[a.get("login")]}'
          + (f' ({PAPEL.get(a["key"], "só sob demanda")})' if a.get("sob_demanda") else "") for a in ag if a.get("enabled")]
    off = [a["key"] for a in ag if not a.get("enabled")]
    return "Habilitadas:\n" + ("\n".join(on) or "nenhuma") + f'\nDesligadas: {", ".join(off) or "nenhuma"}'


def notas(job):
    """Ordem de contribuição do placar, se o job já tem."""
    def linha(n):
        (a, b), erros = n["ordens"], list(dict.fromkeys(filter(None, n["erros"])))
        s = f'- {n["ia"]}: {a}º. {n["motivo"]}' if a == b else f'- {n["ia"]}: {a}º e {b}º. {n["motivo"]}'
        if erros:
            s += ("\n  Erro grave: " if all(n["erros"]) else "\n  Possível erro grave (só numa das ordens): ") + " | na outra ordem: ".join(erros)
        return s
    try:
        p = json.loads((JOBS / job / "placar.json").read_text())
        return (f'## Contribuição de cada IA (tipo: {p["tipo"]})\n\n' + "\n".join(map(linha, p["notas"]))
                + "\n\nDa que mais contribuiu pra conclusão pra que menos, em dois juízos às cegas feitos por IA, com a ordem das respostas trocada.")
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def conferido(job):
    """O que alguém já conferiu no estado real sobre as respostas deste job."""
    c = placar.conferidos(JOBS / job)
    return "## Conferido na prática\n\n" + "\n".join(f'- {ia}: {"acertou" if x["acertou"] else "errou"}. {x["prova"]}' for ia, x in c.items()) if c else ""


def texto(res, job):
    st = res.get("status", "?")
    route = res.get("route") or []
    resp = res.get("responses") or []
    fb = res.get("fable") or {}
    decidiu = bool(fb.get("text")) and bool(res.get("sintese_previa"))
    out = [f"**War Room — job `{job}` — {st}**"]
    if route:
        out.append(f'Rota: {", ".join(route)} ({res.get("reason", "")})')
    if res.get("error"):
        out.append(f'Erro do job: {res["error"]}')
    if res.get("handoff"):
        h = res["handoff"]
        out.append(f'Passagem de bola: {h["de"]} chamou {h["para"]} ({h["motivo"][:200]})')
    if res.get("sintese"):
        quando = "do desempate do Fable" if decidiu else "da réplica"
        out.append(f'## Conclusão (síntese do Opus 5.5 depois {quando})\n\n{res["sintese"]}')
    elif res.get("sintese_erro"):
        e = str(res["sintese_erro"])
        out.append(f'## {e[:1].upper() + e[1:]}\n\nNada foi gravado na memória. As respostas das IAs estão abaixo.')
    if res.get("impasse"):
        if fb.get("text"):
            out.append(f'## Impasse decidido pelo Fable ({float(fb.get("duration_seconds") or 0):.0f}s)\n\n'
                       f'Ponto travado: {res["impasse"]}\n\n{fb["text"]}')
            if res.get("sintese_final_erro"):
                out.append(f'Síntese final: {res["sintese_final_erro"]}. A conclusão acima é a prévia, de antes do desempate, '
                           'e não foi gravada na memória.')
        elif st == "running":
            out.append(f'A roda travou em: {res["impasse"]}\nO Fable foi chamado pra decidir.')
        else:
            motivo = f'o Fable falhou: {str(fb.get("error"))[:200]}' if fb else "o Fable está desligado"
            out.append(f'Impasse sem desempate ({motivo}). Ponto travado: {res["impasse"]}')
    if res.get("sintese"):
        out.append("## Discussão completa")
    if st == "running" and res.get("stage"):
        out.append(f'Etapa: {res["stage"]}')
    if "memoria_itens" in res:
        out.append(f'Memória: {res["memoria_itens"]} registros injetados; {res.get("revisadas", 0)} resposta(s) revisada(s) depois de conferir a memória.')
    for r in resp:
        ag = r.get("agent", "?")
        head = f"### {ag}" + (f' · {r["model"]}' if r.get("model") else "")
        if r.get("duration_seconds"):
            head += f' ({float(r["duration_seconds"]):.0f}s)'
        if r.get("chamada_por"):
            head += f' — chamada por {r["chamada_por"]}'
        if r.get("revisada"):
            head += f' — revisada com memória ({r["revisada"]}: {"; ".join(r.get("buscas_revisao") or [])[:200]})'
        if r.get("revisao_erro"):
            head += f' — revisão falhou: {r["revisao_erro"][:150]}'
        if r.get("error"):
            head += f' — ERRO: {str(r["error"])[:300]}'
        txt = (r.get("text") or "").strip()
        if len(txt) > MAX_TXT:
            txt = txt[:MAX_TXT] + f'\n…[cortado: {len(txt)} caracteres no total; íntegra em {JOBS / job / "result.json"}]'
        out += [head, txt or "(sem texto)"]
        if r.get("replica"):
            out.append(f'**Réplica de {ag}**\n\n{r["replica"]}')
        elif r.get("replica_erro"):
            out.append(f'Réplica de {ag} falhou: {r["replica_erro"]}')
        if r.get("fecho"):
            out.append(f'**Fecho de {ag} depois da decisão do Fable**\n\n{r["fecho"]}')
        elif r.get("fecho_erro"):
            out.append(f'Fecho de {ag} falhou: {r["fecho_erro"]}')
    done = {str(r.get("agent", "")).lower() for r in resp}
    pend = [a for a in route if not any(a in d for d in done)]
    if st == "running":
        out.append(f'Em andamento. Aguardando: {", ".join(pend) or res.get("stage") or "início"}. Consulte de novo com warroom_status.')
    elif resp:
        out.append(f'Pra continuar esta discussão com as mesmas IAs: warroom_perguntar(continuar_job="{job}").')
    if res.get("sintese") and res.get("sintese_fora_da_memoria"):
        out.append(f'Esta conclusão não foi pra memória: {res["sintese_fora_da_memoria"]}.')
    if st != "running" and notas(job):
        out.append(notas(job))
    if st != "running" and conferido(job):
        out.append(conferido(job))
    elif st == "completed" and resp:
        out.append(f'Quando conferir no estado real (teste, log, banco) quem acertou, registre: warroom_resultado(job_id="{job}", acertou=..., errou=..., prova=...).')
    return "\n\n".join(out)
