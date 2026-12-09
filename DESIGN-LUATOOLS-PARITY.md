
# Paridade com luatools-moon — Design

Escopo: alinhar o DeckTools com as mudanças do [`swwayps/luatools-moon`](https://github.com/swwayps/luatools-moon)
entre 04/06/2026 (commit `ac3abf6` do DeckTools, migração Hubcap) e 07/08/2026 (`33026d3c`).

Fora de escopo por não se aplicar ao Decky: instalador one-shot, migração Millennium → Lumen,
flatpak companion, NixOS/distros imutáveis, CloudRedirect, restart do Steam, backup de `.desktop`,
navegação por gamepad no webkit, temas, bundle de diagnóstico, os 34 locales.

## Estado da implementação (03/12/2026)

Nada abaixo foi testado em Deck/Bazzite: só testes de unidade (`tests/`), build e typecheck.

Validado fora do Deck (03/12/2026, Ubuntu no WSL, HOME descartável): o `setup.sh install` do
slsteam-moon v3.0 roda até o fim **sem interação** com `SLSM_SUDO_DENIED=1`, stdin fechado e sem
barramento do usuário (exit 0); cria `~/.local/share/SLSsteam/path/steam` com a marca
`slsteam-moon wrapper`, e o `runtime.classify_flavor` real o reconhece como `slsteam-moon`. Não
existe `library-inject.so` depois da instalação. Sem Steam no ambiente, o drop-in do Game Mode e a
tag do `.desktop` não foram exercitados — isso continua dependendo de Deck/Bazzite.

Corrigidos no caminho (afetam também quem fica no runtime atual):

- `verify_slssteam_injected()` gravava `LD_AUDIT` no `/usr/bin/steam` mesmo com slsteam-moon
  instalado — dois auditores, e o slsteam-moon avisa que isso derruba a Steam. Agora pula.
- o patch de `/usr/bin/steam`/`steam.sh` substituía o arquivo por um `.tmp` `0644`, sem o bit
  de execução; agora preserva o modo.
- `slssteam_config.set_value` reescrevia o `config.yaml` inteiro como `chave: valor` plano,
  apagando `AdditionalApps`, `DlcData` etc.; agora troca só a linha.
- "Instalar dependências" com slsteam-moon instalado sobrescreveria o runtime; agora recusa.
- Headcrab some no slsteam-moon (que força `SafeMode: no`).

| Bloco | Estado | Onde |
| ----- | ------ | ---- |
| A — smart merge | feito | `smart_merge.py`, `downloads.py` |
| B — disponibilidade | feito | `downloads.check_apis_for_app`, `SourceAvailability.tsx` |
| G — fontes em Settings | feito | `sources.py`, `api_manifest.py`, `SourceManager.tsx` |
| H — downloader | feito | `download_progress.py`, `downloads.py` |
| D — fixes | feito, **com desvios** (abaixo) | `fixes.py`, `fix_catalog.py`, `lua_tools_auth.py`, `fix_log.py` |
| E+F — Proton + ProtonDB | feito | `proton.py`, `fixes.py`, `fixLaunch.ts`, `ProtonDbBadge.tsx` |
| C0 — detecção do runtime | feito | `runtime.py`, `RuntimeSettings.tsx` |
| C1 — motor "Steam" | feito, **opt-in** e só com slsteam-moon; o padrão continua DDM | `runtime.py`, `downloads._finalize_install`, `NativeInstall.tsx` |
| C2 — migrar o runtime | feito, **opt-in** com confirmação; o trabalho de risco (wrapper, drop-in do Game Mode, uninstall) é do `setup.sh` do próprio slsteam-moon; backup + rollback automático + reversão em um clique | `runtime_migration.py`, `RuntimeSettings.tsx` |
| C3 — version pinning | feito: `ManifestPins` no `config.yaml` (formato do `src/config.cpp` deles), trava de update, purga de pins e manifests arquivados no uninstall | `manifest_pins.py`, `ManifestPins.tsx`, `slssteam_ops.uninstall_game_full` |
| C4 — aposentar o DDM | feito **para quem usa o motor "Steam"**: ACCELA/.NET deixam de ser exigidos e o DDM não roda. O código do DDM fica, como o próprio C4 pede, enquanto houver usuário no runtime antigo | `installer.py`, `downloads._finalize_install` |

Desvios do bloco D, verificados contra os serviços em 03/12/2026:

- **`index.luatools.work` e `files.luatools.work` morreram**: respondem 301 para a home do site em
  qualquer caminho. Com `follow_redirects`, o `HEAD` antigo terminava em 200 e marcava **todo**
  jogo como tendo fix (e aplicar baixava HTML). A sonda agora trata redirect como 404; o índice e
  a sonda ficam só como último recurso, caso o host volte.
- **O upstream migrou para o lua.tools** (`/api/denuvo/fixes`, público; download por link
  pré-assinado com sessão Supabase). Em vez do OAuth com Discord e callback em `localhost` — que
  não funciona no Game Mode — usamos o **código de login de 6 caracteres** do próprio lua.tools.
- **Catálogo Ryuu**: sem cópia embarcada (`ryuu_index.json`). O catálogo tem ~150 KB, desatualiza e
  é dado de terceiro; usamos cache em `data/` com TTL de 6 h e cópia velha como fallback.
- **onlinefix/perondepot ficou fora**: `api.perondepot.xyz` não respondeu nem em HTTP nem em HTTPS.
  O lua.tools e o Ryuu já cobrem fixes online.
- **Manifestos de DLL/launcher** viraram linhas `Launcher:` no log de fix que já existia
  (`luatools-fix-log-<appid>.log`), em vez de arquivos `.decktools_fix_*` à parte: remover o fix
  remove o registro junto.
- `.rar`/`.7z` dentro de um fix é extraído com `7zz`/`7z`/`7za`/`bsdtar` do sistema, se houver;
  não embarcamos binário.

---

## 0. Como o luatools-moon baixa jogos sem ACCELA

Essa é a diferença arquitetural mais importante entre os dois projetos, e ela **não é uma feature
do plugin** — é uma capacidade do runtime que eles trocaram.

### O achado

O luatools-moon **não tem downloader de depot nenhum**. Não há DepotDownloader, DepotDownloaderMod,
SteamCMD nem .NET em lugar algum do repositório (`grep -riE "depotdownloader|steamcmd|accela|dotnet"`
nos `.lua`/`.sh`/`.json` do plugin retorna zero ocorrências relevantes). O `downloader.sh` deles baixa
**arquivos de fix**, não conteúdo de jogo; o `smart_download.sh` baixa **zips de manifest** das APIs.

Quem baixa o jogo é **o próprio cliente Steam**.

### O mecanismo

Eles trocaram o SLSsteam upstream (`AceSLS/SLSsteam`, o mesmo que o DeckTools instala via
enter-the-wired) pelo fork próprio [`swwayps/slsteam-moon`](https://github.com/swwayps/slsteam-moon),
descrito como *"a branch of SLSsteam with extra protocol handlers, SteamStub support, and a **Lua
manifest importer**"*. Esse fork tem um subsistema inteiro que o upstream não tem:

| Módulo do slsteam-moon                         | Papel                                                                                                                           |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `feats/appinfo_provision.cpp`                 | injeta os depots no`appinfo` que o cliente enxerga, para o jogo ficar instalável                                             |
| `feats/manifeststore.cpp`                     | arquivo durável em`~/.config/SLSsteam/manifests/<depot>_<gid>.manifest`, à prova da purga que o Steam faz no `depotcache` |
| `feats/manifestcode.cpp`                      | resolve o*manifest request code* (que normalmente exige ownership)                                                            |
| `feats/manifestbind.cpp` / `manifestid.cpp` | reescreve o gid planejado pelo`CDepotDownloadMgr` para o gid arquivado                                                        |
| `feats/manifestpins.hpp`                      | trava depot → gid e marca o app como*locked* (não atualiza)                                                                 |

Compare com o upstream `AceSLS/SLSsteam`, cujo `src/feats/` tem só
`achievements`, `apps`, `dlc`, `fakeappid`, `misc`, `ticket`. **Nada de manifest, nada de appinfo.**

O fluxo do luatools-moon ao adicionar um jogo é, então, puramente de *provisionamento*:

```
zip da API  ──►  merge dos .lua  ──►  escreve, atomicamente e com journal de recuperação:
                                       ~/.config/SLSsteam/manifests/<depot>_<gid>.manifest
                                       ~/.config/SLSsteam/manifests/.preferred_<depot>
                                       <steam_root>/config/stplug-in/<appid>.lua   (addappid + chaves)
                                       ~/.config/SLSsteam/config.yaml → ManifestPins:
                                       ~/.config/SLSsteam/lumen_lua_imports.txt
                                              │
                                              ▼
                          slsteam-moon provisiona o appinfo e serve o manifest
                                              │
                                              ▼
                          usuário aperta INSTALAR no Steam → Steam baixa os depots
```

O bloco de pin no `config.yaml` (escrito por `smart_merge.sync_manifest_pins`):

```yaml
ManifestPins:
  1245620:
    locked: true
    depots:
      1245621: "8147880075053503409"
```

`locked: true` impede o Steam de atualizar o jogo por cima do pin — é assim que eles fazem
*version pinning*.

Dois efeitos colaterais do fork que valem registro: o `res/config.yaml` deles diz que
`AdditionalApps` está **deprecado** (a lista de jogos é lida direto de `config/stplug-in/`),
e o `SafeMode` é **forçado a desligado no código** — ou seja, o problema de hash do
`steamclient.so` que motiva o nosso botão *Repair SLSsteam (Headcrab)* simplesmente não existe lá.

### O que isso significa para o DeckTools

O nosso caminho DDM/ACCELA **não é uma escolha ruim, é uma consequência**: com o SLSsteam upstream
não existe provisionamento de appinfo nem manifest binding, então o Steam nunca vai oferecer
"Instalar" para um app não possuído. Baixar por fora com o DepotDownloaderMod é a única saída.

Adotar o download nativo exigiria **trocar o runtime para o slsteam-moon**, o que arrasta junto:

- trocar o instalador (hoje enter-the-wired) e desinstalar o SLSsteam anterior;
- aposentar `write_depot_decryption_keys()` em `config.vdf`, `_run_depot_download()`, toda a
  descoberta/cache do DDM (`_find_ddm_executable`, `_extract_ddm_from_appimage`, ~600 linhas) e
  o `_create_or_update_appmanifest()` — o Steam passa a escrever o ACF sozinho;
- migrar `AdditionalApps` → descoberta por `stplug-in`;
- possivelmente aposentar o Headcrab.

Ganhos: download com resume/verificação do Steam, botão Instalar nativo, sem .NET, sem AppImage,
sem ACF forjado, e version pinning de graça.

**Decisão de design:** entra no roadmap como **bloco C** (seção 6), faseado e opt-in, depois dos
blocos que não dependem de troca de runtime. O merge multi-fonte (bloco A) é pré-requisito natural:
ele melhora o `.lua` que alimenta o DDM exatamente como melhora o que alimenta o Steam.

> Observação: as afirmações acima vêm de leitura das árvores de código dos dois repositórios,
> não de execução. A fase C0 existe justamente para confirmar em Deck real, antes de mexer no
> caminho de download.

---

## 1. Bloco A — agregação multi-fonte (smart merge)

### Problema

`_download_zip_for_app()` (`backend/downloads.py:1920`) é *first-success*: itera as APIs habilitadas
e para na primeira que devolve um zip válido. Se a Hubcap tem a chave de descriptografia mas o
manifest está desatualizado, e a Ryuu tem o manifest novo mas não a chave, as duas falham
individualmente e o jogo não instala — mesmo com toda a informação necessária disponível.

### Solução

Buscar **todas** as fontes habilitadas em paralelo, parsear o `.lua` de cada uma e mesclar.

### Novo módulo: `backend/smart_merge.py`

Stdlib puro e **sem I/O** nas funções centrais (todo acesso a disco/rede fica em `downloads.py`),
para poder testar com `python -c` sem Deck.

```python
@dataclass
class ParsedLua:
    bare: set[int]                 # addappid(id)
    keys: dict[int, str]           # addappid(id, N, "hex64") -> depot -> chave
    manifests: dict[int, str]      # setManifestid(depot, "gid", size) -> depot -> gid

def parse_lua(text: str, *, include_commented: bool = False) -> ParsedLua
def merge_sources(appid: int, sources: list[SourceBundle]) -> MergeResult
def emit_lua(appid: int, result: MergeResult) -> str
def parse_manifest_header(blob: bytes) -> tuple[int, str, int] | None   # (depot, gid, creation_time)
def select_preferred(items: list[ManifestItem], current_gids: dict[int, str]) -> dict[int, str]
def evaluate(appid, sources, depot_info) -> Evaluation
```

**`parse_lua`** precisa de um mini-lexer de Lua, não de regex solto: remove strings (`"`, `'`),
comentários `--` e long brackets `[[ ]]` / `[==[ ]==]` antes de casar as chamadas, senão um
`addappid` dentro de string ou comentário entra no merge. É exatamente o que o `strip_non_code`
deles faz, e é o motivo de ele existir.

O parâmetro `include_commented` é uma divergência necessária: o DeckTools comenta os
`setManifestid()` na instalação (`downloads.py:621`) para o Steam não travar a versão e mostrar
"Atualizar". Sem essa flag, remesclar um jogo já instalado perderia os manifests. Então: parseia
com `include_commented=True` ao reler um `.lua` local, e `False` para conteúdo vindo de fonte.

**`merge_sources`** — a regra de resolução, na ordem:

- `bare`: união simples, com o próprio `appid` sempre presente.
- `manifests`: união (guarda todos os gids vistos por depot, a escolha é do `select_preferred`).
- `keys`: uma chave pode divergir entre fontes. Desempate, em ordem:

  1. `exact` — o gid que a fonte trouxe para esse depot bate com o gid público atual;
  2. `votes` — quantas fontes concordam com aquela chave;
  3. `priority` — a ordem da fonte no `api.json`;
  4. `source_index` — ordem de chegada.

  Conflitos ficam registrados em `result.conflicts` e as fontes que contribuíram em
  `result.contributors` (vão para o log e para a UI).

**`select_preferred`** escolhe um gid por depot: `creation_time` mais novo → bate com o gid público
→ prioridade da fonte → índice → gid lexicográfico. O `creation_time` vem do
`parse_manifest_header`, que lê o cabeçalho binário do `.manifest` (magic + varints de metadata) —
serve também para **validar** que o arquivo é mesmo do depot/gid que o nome promete, antes de
gravar no `depotcache`.

**Divergência deliberada do upstream:** eles parseiam o `appinfo.vdf` binário (`lex_vdf`,
`parse_appinfo_body`, ~120 linhas) para saber depots relevantes e gids públicos. O DeckTools já
consulta `api.steamcmd.net/v1/info/<appid>` em três lugares (`_fetch_steamcmd_manifests`,
`_fetch_depot_os_map`, `_enrich_lua_with_linux_depot`), e essa API entrega `config.oslist` e
`manifests.public.gid` prontos. **Não vamos escrever um parser de appinfo binário.** O
`smart_merge.evaluate()` recebe um `depot_info: dict[int, DepotInfo]` já montado pelo chamador,
o que também deixa a função pura e testável.

`evaluate()` reproduz o veredito de usabilidade deles: só é usável se alguma fonte declarou o
appid *e* existe pelo menos uma chave de depot base relevante (ou, quando não conhecemos nenhum
depot base, qualquer chave). Falhas retornam `reason` em `no_usable_game_lua` / `wrong_app` /
`no_usable_base_key`, que viram mensagem traduzida na UI em vez do genérico "No APIs available".

### Integração em `downloads.py`

`_download_zip_for_app` vira um orquestrador:

1. `_collect_sources(appid)` — `asyncio.gather` sobre as APIs habilitadas, com timeout por fonte,
   respeitando `_is_download_cancelled`. Cada fonte devolve `SourceBundle(name, priority, index, lua_text, manifests: list[tuple[str, bytes]])` ou uma falha com motivo. Os zips são lidos em
   memória (`io.BytesIO` + `zipfile`), sem tocar o disco antes do merge.
2. `evaluate()` com o `depot_info` do SteamCMD. Se `usable == False`, falha com o `reason`.
3. Grava no `depotcache` **só os manifests selecionados** pelo `select_preferred`, depois de
   validados pelo `parse_manifest_header`.
4. `emit_lua()` → comenta os `setManifestid` → `_enrich_lua_with_linux_depot()` → instala.
5. Daqui pra frente **nada muda**: SLSsteam config, `write_depot_decryption_keys`, DDM,
   ACF, snapshot de update.

Estado novo em `DOWNLOAD_STATE` para a UI:

```python
{"status": "aggregating",
 "sources": [{"name": "Sadie (Hubcap)", "status": "ok|missing|error|locked",
              "bytes": 12345, "error": ""}],
 "contributors": ["Ryuu", "Sushi"],
 "conflicts": 2}
```

**Fallback:** se o merge sair inutilizável mas alguma fonte tiver entregue um zip íntegro,
cai no comportamento antigo (instala aquele zip) e loga o motivo. Ninguém regride.

**Setting:** `smartSources` (default ligado) em Settings, para desligar a agregação e voltar ao
first-success caso alguma fonte comece a envenenar merges.

### Pontos de edição

| Camada                                          | Mudança                                                                                       |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `backend/smart_merge.py`                      | módulo novo                                                                                   |
| `backend/downloads.py`                        | `_collect_sources`, reescrita de `_download_zip_for_app`, estado novo                      |
| `main.py`                                     | nenhum método novo (`start_download` já existe); `get_download_status` passa `sources` |
| `src/api.ts`                                  | tipo do retorno de`getDownloadStatus` ganha `sources`/`contributors`                     |
| `src/pages/Downloads.tsx`, `GameDetail.tsx` | lista de fontes durante o download                                                             |
| `src/i18n.ts`                                 | chaves de status e dos três`reason`                                                         |

---

## 2. Bloco B — checagem prévia de disponibilidade

Hoje o usuário só descobre que nenhuma fonte tem o jogo depois de apertar Baixar.

### Backend — `api_manifest.py`

```python
async def check_apis_for_app(appid: int) -> dict:
    # {"success": True, "apis": [
    #    {"name", "builtinId", "available": bool, "status": int,
    #     "locked": bool, "lockReason": "missing_key|missing_cookie"}]}
```

Sonda leve por fonte: `GET` com `Range: bytes=0-0` (mais confiável que `HEAD`, que vários
desses hosts rejeitam), em paralelo, timeout curto. Resultado cacheado por appid com TTL de
5 min, em dict de módulo.

`locked` é decidido **sem rede**: Hubcap sem `api_key` no `api.json` → `missing_key`;
Ryuu sem `ryuu_cookie.txt` → `missing_cookie`. Fonte locked não é sondada, e a UI mostra um
cadeado que leva direto para Settings — que é o ponto do commit `428246b1` deles
("show locked download sources"): antes, fonte sem credencial sumia da lista e o usuário achava
que ela não existia.

Também entra `get_hubcap_stats()` (cota/uso da chave, endpoint `/api/v1/stats`), exibido em Settings.

### Pontos de edição

`api_manifest.py` → `main.py` (`check_apis_for_app`, `get_hubcap_stats`) → `src/api.ts` →
`GameDetail.tsx` (chips de fonte acima do botão Baixar) + `Settings.tsx` (cota Hubcap) + `i18n.ts`.

---

## 3. Bloco D — fixes por índice + crackfix/onlinefix

### 3.1 Índice em vez de sondagem

`check_for_fixes()` (`backend/fixes.py:69-87`) faz dois `HEAD` em `files.luatools.work`. Frágil:
qualquer bloqueio de `HEAD`, 403 de CDN ou timeout vira "fix não existe".

Troca por um `GET` único em `https://index.luatools.work/fixes-index.json`, que devolve
`{"genericFixes": [appid, ...], "onlineFixes": [...]}`. Cache em `data/fixes_index.json` com TTL
de 6h; em falha total, cai no comportamento antigo de sondagem (não perdemos capacidade).

### 3.2 crackfix — catálogo ryuu.lol

Terceira fonte de fix, por catálogo em vez de URL previsível:

- índice: `https://generator.ryuu.lol/files/fixes.json`
  — schema atual `[{appid, name, fixes: [{href, filename, badges}]}]`;
- download: `https://generator.ryuu.lol/fixes/<filename url-encoded>`;
- cópia embarcada em `backend/ryuu_index.json` para funcionar offline no primeiro uso, com
  refresh em background (não bloqueia o `check_for_fixes`), gravando em `data/ryuu_index.json`;
- exige auth Ryuu no download (ver 3.4);
- `badges` distinguem tipos de fix; entradas de hypervisor são filtradas (não funcionam sob Proton).

### 3.3 onlinefix — mirror perondepot

`http://api.perondepot.xyz/all/` é um autoindex nginx de `.rar` sem índice por appid. O casamento
é **por nome**, usando o marcador cirílico `по сети` que separa o nome do jogo do código do fix:

```
<Nome do Jogo> по сети - <code>_Fix_Repair_<Store>[_Vn]_Generic.rar
```

Normalização antes de comparar: minúsculas, remoção de pontuação, `™`/`®`, sufixos de edição.
O índice inteiro é cacheado com TTL e a busca é limitada (o commit `54e965a7` deles é exatamente
"cache the mirror index and bound the lookup" — sem isso, cada clique varre o autoindex inteiro).

`.rar` precisa de extrator. O `unrar` não é garantido no SteamOS; a decisão é usar `7z` se
disponível e, caso contrário, marcar o fix como indisponível com mensagem clara — **não** vamos
embarcar binário como eles fazem (`plugin/backend/bin/7zz`, 3,6 MB).

### 3.4 Auth Ryuu no app

Hoje `save_ryu_cookie()` (`api_manifest.py:144`) só prefixa `session=`. Vira um módulo com:

```python
def normalize_ryuu_credential(raw: str) -> tuple[str, str]   # (header_line, erro)
def get_ryuu_auth_status() -> dict                            # {configured, kind, savedAt}
def clear_ryuu_auth() -> dict
```

`normalize` aceita o que o DevTools costuma copiar: linha `Cookie:` completa, só o valor,
`session=...`, linha `X-Auth-Key` ou a chave crua — e **descarta cookies de terceiros**, guardando
só o valor de sessão do Ryuu.

Quando um download de fix devolve 401/403, o backend limpa a credencial e retorna
`errorCode: "authentication"`; a UI abre o modal de login em vez de mostrar erro genérico. É o
comportamento do `get_apply_status` deles, e evita o loop de "tenta de novo com sessão morta".

### Pontos de edição

`backend/fixes.py` (índice), `backend/crackfix.py` + `backend/onlinefix.py` (novos),
`backend/ryuu_auth.py` (novo), `backend/ryuu_index.json` (embarcado, entra no zip de release) →
`main.py` (`get_ryuu_auth_status`, `save_ryuu_credential`, `clear_ryuu_auth`, `resolve_online_fix`)
→ `src/api.ts` → `GameDetail.tsx` (cards de fix + modal de auth) → `i18n.ts`.

> `backend/ryuu_index.json` precisa ser adicionado à lista de arquivos do
> `.github/workflows/release.yml` — hoje o zip leva `backend/` inteiro, então basta conferir.

---

## 4. Bloco E+F — fixes conscientes de Proton + badge ProtonDB

O DeckTools aplica fixes copiando DLLs para a pasta do jogo (`fixes.py:146`). Em Linux isso não
basta: sob Proton, o Wine carrega as **builtin** `steam_api64.dll`/`OnlineFix64.dll` e ignora as
que o fix largou. O sintoma é o fix "não fazer nada".

### `backend/proton.py` (novo)

```python
NATIVE_RUNTIMES = {"steamlinuxruntime", "steamlinuxruntime_scout",
                   "steamlinuxruntime_soldier", "steamlinuxruntime_sniper",
                   "steamlinuxruntime_1.0"}

def compat_tool_for_app(appid: int) -> str | None   # lê config/config.vdf → CompatToolMapping
def is_proton_forced(appid: int) -> bool            # nome não-vazio e fora de NATIVE_RUNTIMES
def build_dll_overrides(dll_names: list[str]) -> str
def merge_launch_options(current: str, overrides: str) -> str
def read_launch_options(appid: int) -> str          # userdata/*/config/localconfig.vdf
```

Detalhes que importam:

- `CompatToolMapping` vive em `<steam_root>/config/config.vdf`, e **só** guarda a escolha explícita
  do usuário. O `appcache/appinfo.vdf` é outro arquivo e não serve aqui. Reusar o parser VDF de
  `steam_utils.py`, mas com casamento **ancorado por aspas** (`"5900" {`) — senão `5900` casa
  dentro de `285900`.
- Steam Linux Runtime é container, não Wine: forçar um deles num jogo nativo continua nativo,
  então conta como "não Proton".
- `build_dll_overrides` gera override **só das DLLs que o fix realmente trouxe**
  (`WINEDLLOVERRIDES="onlinefix64,steam_api64=n,b"`), nunca uma lista genérica.
- `merge_launch_options` é idempotente: preserva o que o usuário já tem (`mangohud`,
  `gamemoderun`, …) e o `%command%`, e reaplicar não duplica nada.

### Escrita das launch options — divergência do upstream

O luatools-moon lê e escreve `localconfig.vdf` porque o webview de store page deles não tem acesso
ao `SteamClient`. **Nós temos.** O backend só *calcula* a string; o frontend aplica com
`SteamClient.Apps.SetAppLaunchOptions(appid, value)`. Sem risco de corromper `localconfig.vdf`,
sem precisar reiniciar o Steam. Leitura continua pelo arquivo (mais confiável que o store).

### Launcher do crack

Alguns cracks trazem o próprio `Launcher.exe`, que é o ponto de entrada real. Durante a extração,
`fixes.py` passa a registrar os executáveis que o fix trouxe em `.decktools_fix_launchers` dentro
da pasta do jogo. `get_fix_launch_options(appid)` devolve `"<caminho abs>" %command%`.

Só redirecionamos para launcher que o **fix** trouxe — nunca para um `launcher.exe` que já
existia no jogo.

### Gate de UI

Se o fix é Windows e `is_proton_forced(appid) == False`, o card avisa que é preciso forçar Proton
em Propriedades → Compatibilidade antes de aplicar. Aplicar sem isso é ruído garantido.

### Badge ProtonDB

`get_protondb_status(appid)` → `https://www.protondb.com/api/v1/reports/summaries/<appid>.json`,
campo `tier` (`platinum`/`gold`/`silver`/`bronze`/`borked`/`pending`). Cache em memória por sessão,
404 → "sem relatórios". Badge colorido no header do `GameDetail`.

### Pontos de edição

`backend/proton.py` (novo), `backend/fixes.py` (manifesto de launchers, gate) → `main.py`
(`is_proton_forced`, `get_fix_launch_options`, `get_protondb_status`) → `src/api.ts` →
`GameDetail.tsx` (badge + gate + aplicar launch options via `SteamClient`) → `i18n.ts`.

---

## 5. Bloco G+H — CRUD de fontes + downloader robusto

### 5.1 Gerência de fontes em Settings

Hoje `Settings.tsx:179` mostra a seção `apis` só como leitura. Passa a ter CRUD sobre o `api.json`:

```python
def get_all_apis() -> dict          # inclui disabled, builtinId, credential state
def add_custom_api(name, url, success_code, unavailable_code) -> dict
def toggle_api(index, enabled) -> dict
def rename_api(index, name) -> dict
def remove_api(index) -> dict
def reorder_apis(order: list[int]) -> dict
```

Regras: fontes builtin (`hubcap`, `ryuu`, `sushi`) podem ser desabilitadas e reordenadas mas
**não removidas** nem renomeadas para outro `builtin_id` — é o que o `api_manifest.lua` deles
protege com o mapa `builtin_id`. URL custom precisa conter `<appid>` e ser `http(s)`.
Toda escrita é atômica (tmp + `os.replace`), porque a ordem do `api.json` agora é a `priority`
do merge do bloco A.

### 5.2 Downloader

- **Erros amigáveis**: mapa de `(status, contexto) → chave de i18n`. Hoje um 403 de CDN aparece
  como "Both URLs failed: ...". Passa a ser "Fonte recusou a conexão (403) — verifique a chave".
- **Log por download**: `data/logs/download_<appid>.log` com timestamp, fonte tentada, status,
  bytes e resultado. Rotação simples (mantém os 20 últimos). Hoje tudo se perde no log do Decky.
- **Barra monotônica**: o progresso nunca regride. Quando a fonte troca ou o total é revisado, o
  percentual é clampado ao máximo já atingido — o problema que o commit `172bdf3c` deles resolve.
- **Tamanho agregado**: soma dos tamanhos de depot do SteamCMD como `totalBytes` da fase DDM,
  em vez de `Content-Length` por arquivo.
- **Tolerância a link lento**: piso de abort de 1 KB/s por 45s no depot download. O default
  atual mata transferência grande em link ruim — eles mediram 11 MB em 2s numa conexão e
  não-terminado após 5 min em outra.

### Pontos de edição

`api_manifest.py` (CRUD), `downloads.py` (erros, log, clamp, tamanho, timeouts) → `main.py`
(6 métodos novos) → `src/api.ts` → `Settings.tsx` (lista editável) → `i18n.ts`.

---

## 6. Bloco C — download nativo pela Steam

Objetivo: o jogo aparecer com botão **Instalar** no Steam e ser baixado pelo próprio cliente,
com resume, verificação e ACF de verdade — aposentando o DepotDownloaderMod.

Pré-requisito duro: **trocar o runtime** de enter-the-wired (`AceSLS/SLSsteam`) para
`swwayps/slsteam-moon`, pelos motivos da seção 0. Por isso o bloco é faseado: cada fase entrega
valor sozinha e nenhuma quebra quem está no runtime atual.

### O que o release do slsteam-moon realmente contém

Verificado baixando `slsteam-moon-linux-2.8-lumen.zip` (4,6 MB, v2.8 de 21/07/2026):

```
setup.sh
bin/SLSsteam.so
bin/library-inject.so
res/config.yaml
tools/  (Steamless CLI + shims de .desktop/launcher)
docs/LICENSE/
```

**Não há Lumen no zip.** O sufixo `-lumen` é só o rótulo da linha de release deles; o binário não
depende do Lumen, que é o carregador de plugins (substituto do Millennium) e no nosso caso é
substituído pelo Decky. Isso derruba o maior risco da migração — dá para adotar o runtime sem
arrastar a stack de UI deles.

Detalhe secundário: o zip já traz o Steamless, que hoje baixamos em `backend/steamless.py`.
Redundante, não conflitante.

### Fase C0 — detecção e coexistência

Nenhuma mudança de comportamento. Só passamos a saber em que runtime estamos.

Novo `backend/runtime.py`:

```python
def detect_slssteam_flavor() -> str   # "slsteam-moon" | "enter-the-wired" | "none"
def get_runtime_info() -> dict        # {flavor, version, injection, supportsNativeDownload}
```

Sinais de detecção (todos baratos, sem rede):

- `~/.local/share/SLSsteam/path/steam` existindo e contendo `# slsteam-moon wrapper`;
- ~~`~/.local/share/SLSsteam/library-inject.so`~~ — **não serve**: o `setup.sh` atual do
  slsteam-moon apaga esse arquivo (verificado em 03/12/2026);
- tag `X-SLSteamMoon-Patched=true` nos `.desktop`;
- a nossa injeção atual: patch `LD_AUDIT` no `steam.sh` (enter-the-wired).

Exposto em `get_platform_summary()` e mostrado em Settings. **Entrega desta fase:** conseguir
diagnosticar instalação sem adivinhar, e validar em Deck real a pergunta em aberto da seção 0 —
o slsteam-moon oferece mesmo o botão Instalar para um app não possuído?

### Fase C1 — caminho de provisionamento (dual-path)

> **Implementado sem `provision.py`** (03/12/2026): o `manifestbind.cpp` do slsteam-moon lê
> `<steam_root>/depotcache/<depot>_<gid>.manifest` e o `.lua` de `stplug-in/` — exatamente o que o
> pipeline do bloco A já grava. O `~/.config/SLSsteam/manifests/` é o arquivo interno do runtime
> (`ManifestStore`), que ele mesmo mantém. Então o motor "steam" só pula DDM/ACF/Proton e entrega
> para a Steam (`SteamClient.Installs.OpenInstallWizard` + progresso lido do ACF).

Plano original — novo `backend/provision.py`, o análogo do `publish_preview` deles. Dado o resultado
do merge do bloco A, escreveria:

| Alvo                                                    | Conteúdo                             |
| ------------------------------------------------------- | ------------------------------------- |
| `~/.config/SLSsteam/manifests/<depot>_<gid>.manifest` | manifests selecionados                |
| `~/.config/SLSsteam/manifests/.preferred_<depot>`     | gid preferido por depot               |
| `<steam_root>/config/stplug-in/<appid>.lua`           | `addappid` + chaves (já fazemos)   |
| `~/.config/SLSsteam/config.yaml` → `ManifestPins:` | só quando o usuário pinar (fase C3) |
| `~/.config/SLSsteam/luaappids.yaml`                   | fallback para appid manual            |

`start_download` ganha `engine: "auto" | "ddm" | "steam"`. Em `auto`, escolhe `steam` quando
`detect_slssteam_flavor() == "slsteam-moon"`, senão `ddm`. Nada muda para quem está no runtime atual.

Com `engine="steam"` o pipeline **pula** `_run_depot_download`, `_create_or_update_appmanifest` e
`write_depot_decryption_keys` — o Steam escreve o ACF sozinho e o slsteam-moon entrega as chaves.

Duas coisas que ficam melhores do que no luatools-moon, porque temos `SteamClient`:

- **Disparar a instalação** em vez de instruir o usuário: `SteamClient.Installs.OpenInstallWizard([appid])`
  a partir do frontend. *A verificar na fase C0* — se não funcionar para app recém-provisionado,
  cai para instrução na UI.
- **Barra de progresso real**: em vez de inventar estado, ler `StateFlags`, `BytesDownloaded` e
  `BytesToDownload` do `appmanifest_<appid>.acf` em polling. É o progresso verdadeiro do Steam,
  não uma estimativa.

Um ponto que o `appinfo_provision.hpp` deles deixa explícito e que precisamos respeitar: título
Windows-only precisa de `CompatToolMapping` de Proton, senão o Steam trata como "sem plataforma
aplicável" e a instalação commita 0 bytes. O runtime faz isso sozinho (`g_needProton`), mas o
`proton.py` do bloco E já nos dá como verificar e avisar na UI.

### Fase C2 — migração de runtime (opt-in, reversível)

A fase invasiva. Instalar o slsteam-moon como dependência alternativa em Settings → Dependências,
mutuamente exclusiva com o enter-the-wired.

Passos, e as armadilhas de cada um:

1. **Mesmo diretório.** Os dois instalam em `~/.local/share/SLSsteam`. Migrar = preservar
   `~/.config/SLSsteam/config.yaml` (o slsteam-moon lê o mesmo arquivo, com superset de chaves),
   remover os binários antigos, rodar `setup.sh install`.
2. **Remover a nossa injeção antes.** O enter-the-wired é injetado por patch de `LD_AUDIT` no
   `steam.sh` (`paths.py`); o slsteam-moon usa um **wrapper** em `$SLSDIR/path/steam`. Mecanismos
   diferentes — deixar os dois é injeção dupla.
3. **Game Mode.** É aqui que mora o risco. O Game Mode do SteamOS sobe
   `steam-launcher.service` → `$STEAMOS_STEAM_LAUNCHER` → `exec steam` resolvido por `PATH`.
   A saída deles é um **drop-in systemd de usuário** que prepende `$SLSDIR/path` ao `PATH` e
   re-executa o launcher da distro sem alterá-lo. Em host gamescope não-SteamOS, um
   `sessions.d/steam` exportando `STEAMCMD` com os flags do cliente preservados.
   Ambos precisam de reversão em um clique e de sentinela no arquivo (`# managed-by: decktools`)
   para nunca removermos configuração que não é nossa.
4. **Headcrab vira no-op.** O slsteam-moon força `SafeMode: no` no código, então o botão
   *Repair SLSsteam (Headcrab)* não tem função nesse runtime — esconder quando o flavor for
   slsteam-moon, em vez de deixar um botão que não faz nada.
5. **`AdditionalApps` deprecado.** Continuar escrevendo por compatibilidade, mas a descoberta
   passa a ser por `stplug-in`.

### Fase C3 — version pinning

O que o download nativo destrava. UI para listar os gids arquivados por depot, escolher um e
gravar `ManifestPins` com `locked: true` (trava a atualização). No uninstall, purgar pins e
manifests arquivados — os commits `29a21d99` e `68369250` deles são exatamente esses dois esquecimentos.

É aqui, e **só** aqui, que o journal de recuperação transacional do `publish_preview` deles passa
a valer a pena: a publicação vira cinco arquivos, incluindo o `config.yaml` do usuário. Enquanto
escrevemos um `.lua`, `os.replace` basta (ver seção 7).

### Fase C4 — aposentar o DDM (condicional)

Só se C2 virar o caminho padrão e se provar em campo. Remove `_run_depot_download`,
`_find_ddm_executable`, `_extract_ddm_from_appimage`, `_copy_ddm_from_tree`, o cache do DDM,
`_create_or_update_appmanifest` e a dependência de .NET — cerca de 600 linhas e três dependências
externas. Manter o DDM como fallback enquanto houver usuário no runtime antigo.

### Riscos específicos do bloco C

| Risco                                                       | Mitigação                                                                                                                                                                                              |
| ----------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Hook de Game Mode quebrar o boot do Steam no Deck           | opt-in explícito, sentinela nos arquivos, reversão em um clique, testar em Bazzite antes de SteamOS                                                                                                    |
| Injeção dupla (steam.sh + wrapper)                        | remover a injeção antiga como passo obrigatório da migração, e verificar depois                                                                                                                     |
| Usuário migrar e perder os jogos já instalados via DDM    | os jogos continuam no disco com ACF; validar que o Steam os reconhece antes de liberar a migração                                                                                                      |
| slsteam-moon não oferecer Instalar para app não possuído | é a pergunta que a fase C0 responde — se falhar, o bloco C morre em C0, sem custo                                                                                                                      |
| Nosso Steamless conflitar com o do runtime                  | detectar o binário do runtime e reusar em vez de baixar                                                                                                                                                 |
| Release só publicado na linha`-lumen`                    | resolver o asset por convenção (regex), como o instalador deles faz, e não por nome fixo                                                                                                              |
| ~~slsteam-moon mover a porta do CEF e quebrar o Decky~~    | **não se aplica**: `src/feats/cefport.hpp` tem um gate `deckyPresent` que mantém o CEF em 8080 quando o Decky Loader está instalado, exatamente porque o injetor do Decky é hardcoded nela |

### Perguntas em aberto (responder na C0, em Deck real)

1. **O Steam convive com o Decky nesse runtime?** — ver "Evidência de campo" abaixo; é a pergunta
   de maior risco, e não é sobre download.
2. App não possuído provisionado pelo slsteam-moon mostra **Instalar** e baixa até o fim?
3. `SteamClient.Installs.OpenInstallWizard([appid])` funciona para esse app, ou só pela UI da loja?
4. O `appmanifest.acf` escrito pelo Steam traz `BytesDownloaded`/`BytesToDownload` utilizáveis
   para a barra de progresso?
5. O drop-in de `steam-launcher.service` sobrevive a atualização do SteamOS?
6. Migrar preservando `config.yaml` mantém `FakeAppIds`/`DlcData`/tokens funcionando?

### Evidência de campo (levantada em 10/08/2026)

**A favor do mecanismo de download:**

- Não é experimental para eles: é o **único** caminho de download do luatools-moon, sem fallback.
  Se não funcionasse, o projeto não existiria.
- Issue [#2](https://github.com/swwayps/luatools-moon/issues/2) (fechada): a discussão é sobre
  *branches beta*, não sobre o download base. O mantenedor: *"I tested it here and it works fine"*;
  o usuário confirma *"it is working now"*. Um terceiro nota que a versão ACCELA também não tinha
  branches beta — ou seja, não é regressão.
- O código tem cicatriz de depuração real. O `appinfo_provision.hpp` documenta a falha que eles
  bateram (reescrever o buffer PICS em voo furava a validação SHA-1 do Steam e travava o login de
  cache frio em loop), o sintoma exato (`0 mounted depots`, install de 0 B no `content_log.txt`) e
  a solução que ficou. Tem até nota datada: *"proven on the VM 2026-06-05 with Binding of Isaac
  250900"*. Código com essa forma é código que rodou contra a realidade.

**Contra, e é o que importa para nós:**

- Issue [#9](https://github.com/swwayps/luatools-moon/issues/9) (**aberta**, 08/08/2026):
  *"Steam crash with deckyloader"* — Steam Deck, Decky instalado, adiciona o LuaTools, o Steam
  crasha logo ao abrir; remove o Decky, para de crashar. **Sem comentários, sem correção.**
- Issue [#8](https://github.com/swwayps/luatools-moon/issues/8) (aberta): Steam travando em
  "loading user data" depois de adicionar jogos.
- O caminho `manifestsynth` (appinfo sintetizado para apps *token-locked*) indica que nem todo
  jogo passa pelo caminho feliz.

### O que o slsteam-moon faz de fato a respeito do Decky

Levantado no código, não em suposição (clone de 206 commits, busca por "decky"):

- **Existe exatamente um commit sobre Decky**: `a880c9c`, 30/06/2026,
  *"feat(cefport): keep debug port on 8080 when Decky Loader is present"*.
- **Detecção**: `CefPort::deckyPresent()` checa se existe `$HOME/homebrew/services/PluginLoader`.
  Tem teste unitário (`tools/test_cefport.cpp`).
- **Efeito**: com Decky presente, o slsteam-moon não reescreve a porta do CEF, apaga o contrato
  obsoleto, e Lumen e Decky compartilham a 8080.
- O commit entrou **antes** da v2.8 (21/07), que é a release atual — ou seja, quem abriu a #9 em
  08/08 já tinha essa correção.

E o `main.cpp:217` traz uma afirmação do autor que é importante e **contraria a hipótese que este
documento sustentava antes**:

> *"both share the endpoint (multiple CDP clients coexist on one CEF target — **verified on
> Bazzite**)"*

### Correção: a causa da #9 está em aberto

Uma versão anterior desta seção afirmava que o crash da #9 era "quase certamente" o Lumen
disputando o SharedJSContext com o Decky. **Isso está fraco demais para se sustentar**: o autor
diz ter verificado justamente essa convivência, com dois clientes CDP no mesmo target, no Bazzite.

O que resta de sólido:

| Fato                                                         | Estado                                          |
| ------------------------------------------------------------ | ----------------------------------------------- |
| Conflito de porta CEF (Decky hardcoded em 8080)              | **resolvido e testado** desde 30/06       |
| Dois clientes CDP no mesmo target                            | autor afirma ter verificado no**Bazzite** |
| Crash com Decky em**Steam Deck / SteamOS** (#9, 08/08) | **em aberto, sem log, sem resposta**      |

A diferença entre "verificado no Bazzite" e "crash no Deck" é exatamente o Game Mode / sessão
gamescope — o mesmo lugar onde a fase C2 é invasiva. Pode ser isso, pode ser o Lumen, pode ser
outra coisa.

**Conclusão honesta:** o slsteam-moon *trata* o Decky, e trata de forma deliberada e testada, mas
só no nível da porta. A convivência completa em SteamOS não está demonstrada por ninguém — nem
a favor nem contra. A C0 continua sendo a única forma de saber, e a nossa vantagem estrutural
continua valendo (não instalamos o Lumen, então rodamos com um injetor CDP a menos que a stack
da #9), mas ela é **atenuante, não garantia**.

### Protocolo de teste da C0

Antes de qualquer código. Em Deck secundário, Bazzite ou com imagem de backup — **não** na máquina
principal, porque o passo 2 mexe na injeção do Steam.

O ponto do teste é **isolar a variável que a #9 não isola**: instalar o slsteam-moon **sozinho,
sem Lumen**, que é a nossa configuração real.

1. Backup de `~/.config/SLSsteam/config.yaml`, `~/.local/share/SLSsteam/` e do `steam.sh`.
2. Baixar o release do slsteam-moon (`slsteam-moon-linux-2.8-lumen.zip` — o sufixo é rótulo, não
   tem Lumen dentro) e rodar `setup.sh install`. Remover antes a nossa injeção `LD_AUDIT` do
   `steam.sh`. **Não rodar o `install.sh` do luatools-moon** — é ele que traz o Lumen junto.
3. **Com o Decky instalado**, abrir o Steam.
   - Não crashou → a hipótese se confirma: o conflito era Lumen × Decky, e o bloco C segue.
   - Crashou → o problema é do slsteam-moon com o Decky, e o bloco C para aqui até haver
     correção upstream. Nada mais precisa ser testado.
4. Copiar para `config/stplug-in/` um `.lua` de jogo não possuído que o DeckTools já tenha
   baixado. Reiniciar o Steam.
5. O jogo aparece na biblioteca com **Instalar**? Instalar e observar `content_log.txt` —
   `0 mounted depots` ou install de 0 B significa provisionamento falhando.
6. Baixando: conferir se `appmanifest_<appid>.acf` traz `BytesDownloaded`/`BytesToDownload`
   utilizáveis (responde a pergunta 4) e se o jogo abre.
7. Restaurar os backups.

Passos 3 e 5 respondem sozinhos se o bloco C é viável. O resto é detalhe de implementação.

---

## 7. Bloco L — equivalente ao Lumen

### O que o Lumen é

Terceiro componente da stack deles (slsteam-moon + Lumen + plugin). Pelo README: *"a lightweight,
millennium-less bridge for slsteam-moon: a single static Lua binary that injects the LuaTools
frontend through Steam's CEF remote-debugging endpoint (CDP) and hosts the Lua backend over a
loopback RPC"*.

Concretamente, o `injector.lua` conecta no endpoint CDP do Steam e injeta JS em **dois targets
CEF**: a *store web view* (onde a UI do LuaTools vive) e o *SharedJSContext* (onde vive o
`SteamClient`). A ponte RPC é `Runtime.addBinding` + `Runtime.bindingCalled`, despachando para o
backend Lua no mesmo processo.

### O que o Decky já é

Antes de projetar qualquer coisa, o mapeamento honesto:

| Lumen                                                                   | Já temos                                                                  |
| ----------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| binário Lua estático sidecar + loop CDP                               | Decky Loader                                                               |
| injeção no SharedJSContext                                            | o Decky injeta o bundle do plugin                                          |
| polyfill`Millennium.callServerMethod` via binding CDP                 | `callable()` do `@decky/api` → `src/api.ts`                         |
| re-injeção idempotente na recriação de contexto, re-attach no close | o Decky faz                                                                |
| `lifecycle.lua` (`on_load`/`on_unload`)                           | `definePlugin()` / `onDismount` (`src/index.tsx:64`)                 |
| `menu/*.js` — menubar, overlay, abas de config/updates/about         | páginas React + QAM (`GameList`, `Settings`, `Downloads`, `Help`) |
| `notifyqueue.lua`, `gamepad-toasts.js`                              | `toaster` do Decky                                                       |
| `restart_steam.sh`                                                    | `restart_steam` em `main.py`                                           |
| `slsconfig.lua`, `slsmenu.lua`                                      | `backend/slssteam_ops.py` + Settings                                     |

**Reimplementar o Lumen inteiro seria reimplementar o Decky.** A grande maioria do que ele faz já
existe no nosso stack, e melhor: temos React e `SteamClient` de primeira classe, eles têm JS
injetado por CDP.

Então "a nossa implementação do Lumen" não é um port — é cobrir o que sobra.

### O gap real

Duas coisas que o Decky não cobre.

**1. A store web view.** É um target CEF *separado* do SharedJSContext. O `routerHook.addPatch`
que usamos em `src/index.tsx:18` patcha rotas React — alcança a **página de biblioteca**, não a
**página da loja**. É por isso que o luatools-moon consegue pôr badge do ProtonDB, botão de
adicionar jogo e menu de fixes direto na loja do Steam, e nós não.

E tem uma armadilha que o `polyfill.lua` deles documenta: o **CSP `connect-src` da página da loja
proíbe fetch para loopback**. Por isso eles usam `Runtime.addBinding` — CDP não passa pelo CSP da
página. Qualquer tentativa nossa de falar com o backend a partir da store esbarra nisso primeiro.

**2. Modo degradado.** O `boot.lua` deles roda em *"settings-menu only"* quando o backend do
plugin não carrega, em vez de morrer junto. Nosso `main.py` já mitiga metade disso com imports
dentro dos métodos (regra 8 do `CLAUDE.md`), mas no frontend um método que falha ainda pode
derrubar a seção inteira.

### L1 — superfícies do Lumen, do jeito Decky (sem máquina nova)

Portar o que o Lumen *entrega*, na UI React que já temos. Quase tudo já está agendado em outros
blocos; L1 é garantir que exista e seja navegável por gamepad:

| Superfície do Lumen                                 | Onde entra                         |
| ---------------------------------------------------- | ---------------------------------- |
| `fixesmenu.lua` — menu de fixes no header do jogo | amplia o`libraryPatch` existente |
| `ryuulogin.lua` — modal de login                  | bloco D                            |
| badge ProtonDB na página do jogo                    | bloco F                            |
| `manifestpins.lua` — UI de pins                   | bloco C3                           |
| `about.lua` — versões dos componentes            | seção em Settings                |
| `notifyqueue.lua` — fila de toasts                | `toaster` do Decky               |

Custo quase zero: é consequência dos outros blocos, não trabalho novo.

### L2 — injetor CDP para a store: **descartado**

> Revisto em 10/08/2026, depois da análise da issue #9 (seção 6). O desenho abaixo fica
> registrado como caminho **não** recomendado, com o motivo.

A issue #9 do luatools-moon ("Steam crash with deckyloader") tem como explicação mais provável
dois clientes CDP disputando o mesmo contexto: o Lumen ataca o SharedJSContext, o Decky também,
ambos na porta 8080. Construir o L2 seria colocar o DeckTools **exatamente nessa posição** — um
segundo cliente CDP anexado ao mesmo Steam que o Decky.

Mesmo mirando outro target (a store web view em vez do SharedJSContext), continuaríamos sendo um
segundo attach no mesmo endpoint. É a mesma classe de risco, e é a classe de risco que este
projeto existe para evitar: portar tudo direto via Decky em vez de empilhar injetores.

**Decisão: não construir.** Integração com a página da loja fica como capacidade que abrimos mão
conscientemente. Se um dia virar requisito, o pré-requisito é entender a causa raiz da #9 —
não contorná-la.

O desenho, para referência caso isso mude:

<details>
<summary>Desenho descartado do injetor CDP</summary>

Novo `backend/cef_inject.py`, stdlib puro (regra 3 — nada de `websockets`):

```python
def resolve_cef_port() -> int                 # 8080; contrato como fallback
async def list_targets(port) -> list[dict]    # GET /json
async def attach(ws_url) -> CdpSession        # upgrade HTTP + handshake RFC 6455
async def inject(session, js: str) -> None    # Page.addScriptToEvaluateOnNewDocument
```

Decisões:

- **WebSocket em stdlib** é upgrade HTTP + framing RFC 6455 — cerca de 150 linhas, sem dependência.
  O `http_client.py` já mostra o padrão de fazer isso na mão sobre `urllib`.
- **Porta: 8080, e ponto.** O `cefport.hpp` do slsteam-moon mantém o CEF em 8080 sempre que
  detecta o Decky instalado (gate `deckyPresent`), e nesse caso apaga o arquivo de contrato. Como
  o Decky é pré-requisito nosso, 8080 é o caso normal. Ler
  `~/.local/share/Lumen/cef_port` fica só como fallback defensivo — e, se lermos, validar o dono
  via campo 22 de `/proc/<pid>/stat` como eles fazem, senão uma sessão anterior envenena a conexão.
- **Ponte RPC pelo mesmo caminho deles**: `Runtime.addBinding("__decktoolsSend")` +
  `Runtime.bindingCalled` → despacha para os métodos de `main.py` →
  `Runtime.evaluate("__decktoolsResolve(id, json)")`. É o que contorna o CSP da store.
- **Bundle próprio e pequeno.** Não portar o `luatools.js` deles (450 KB). Só o que a store
  precisa: badge, botão de adicionar, entrada para o menu de fixes.
- **Idempotência**: re-injetar em `Page.frameNavigated` e re-attachar no close do socket.

Riscos que já apontavam para o descarte, e que a #9 confirmou:

- é a única parte do projeto que rodaria **fora do modelo do Decky**;
- a store é HTML da Valve: seletor quebra a cada redesign;
- dois clientes CDP no mesmo Steam — o gate `deckyPresent` deles resolve a *porta*, não o
  *attach duplo*.

</details>

### L3 — resiliência

Estado de erro por seção no frontend em vez de tela branca, espelhando o *settings-menu only* do
`boot.lua` deles: um método que falha degrada aquela seção, não a página.

### Decisão

**Não portamos o Lumen, e não construímos um.** L1 sai de graça junto de D/F/C3, L3 é higiene, e
L2 está descartado: era a única peça que exigiria código novo, e é justamente a que reintroduz o
problema que a issue #9 provavelmente descreve.

O bloco L, no fim, não é trabalho — é a decisão explícita de **não** empilhar um segundo injetor,
e de aceitar a página da loja como superfície que não teremos. Todo o resto do que o Lumen entrega
já está coberto pelo Decky ou agendado em outros blocos.

---

## 8. Ordem, riscos e verificação

### Ordem

1. **A** — smart merge. Base de tudo; `priority` do `api.json` só passa a significar algo aqui,
   e o bloco C consome o resultado do merge.
2. **B** — checagem prévia. Reusa o probe e o estado de credencial do A.
3. **G+H** — CRUD e downloader. Fecha o ciclo de fontes; barato depois de A e B.
4. **D** — fixes por índice. Independente, pode ir em paralelo.
5. **E+F** — Proton-aware. Depende de D para o manifesto de launchers, e o `proton.py` é
   reaproveitado pelo bloco C.
6. **C0** — detecção. Pode ir a qualquer momento, é isolado; quanto antes rodar em Deck real,
   antes sabemos se C1–C4 são viáveis.
7. **C1 → C2 → C3 → C4** — só depois de A (o merge alimenta o provisionamento) e da C0 responder
   as perguntas em aberto.
8. **L1/L3** — sem posição própria: L1 é consequência de D/F/C3, L3 é higiene contínua.
   **L2 está descartado** (seção 7).

### Riscos

| Risco                                                         | Mitigação                                                                              |
| ------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| Merge produzir`.lua` pior que a melhor fonte isolada        | fallback para first-success + setting`smartSources`                                    |
| Buscar N fontes em paralelo estourar cota da Hubcap           | probe do bloco B usa`Range: bytes=0-0`; cache de 5 min por appid                       |
| `parse_lua` aceitar lixo de fonte hostil                    | validar chave como hex de 64, depot como inteiro positivo, gid como decimal ≤`2^64-1` |
| Escrever manifest errado no`depotcache`                     | `parse_manifest_header` confere depot+gid antes de gravar                              |
| `.rar` do onlinefix sem extrator no SteamOS                 | detectar`7z`; sem ele, marcar indisponível                                            |
| Endpoints (`index.luatools.work`, ryuu, perondepot) caírem | cache com TTL + índice embarcado + fallback para o caminho antigo                       |

Não vamos portar o journal de recuperação transacional do `publish_preview` deles. Ele existe
porque escrevem em cinco arquivos, incluindo o `config.yaml` do SLSsteam; o nosso `emit_lua`
escreve **um** `.lua`. `os.replace` atômico resolve. Na fase C3 (version pinning), que publica
cinco arquivos incluindo o `config.yaml` do usuário, aí sim o journal vira necessário.

### Verificação

Sem suíte automatizada no projeto, o portão é:

```bash
pnpm run build
npx tsc --noEmit
python -m py_compile main.py backend/*.py
```

`smart_merge.py` é puro de propósito, então dá para exercitar direto:

```bash
python -c "import sys; sys.path.insert(0,'backend'); import smart_merge; ..."
```

Todo o resto **exige teste manual em Deck real ou Bazzite** — em especial: merge com Hubcap+Ryuu
no mesmo jogo, gate de Proton num jogo nativo, e o download com o `.lua` mesclado passando pelo DDM.

### i18n

Toda string nova entra nos dois blocos (`en` e `pt-BR`) de `src/i18n.ts`. Blocos que mais
adicionam chaves: A (status de fonte, 3 `reason`), B (cadeado e motivos), D (auth Ryuu, tipos
de fix), E (gate de Proton, tiers do ProtonDB).
