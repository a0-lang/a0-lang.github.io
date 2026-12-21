# A0 (`.a0`)

**Uma linguagem de programação pensada para IAs escreverem na velocidade do hardware — e para humanos auditarem sem esforço.**

Linguagens tradicionais (Python, C, Rust, JavaScript) foram criadas para olhos e mãos humanas. A **A0** inverte essa lógica: sintaxe **ASCII micro** de mínimo custo em bytes e tokens, compilação nativa otimizada (`GCC -O3`, *branchless* e OpenMP paralelo), erros estruturados em JSON para autocorreção da IA e tradução automática para leitura humana.

- **Nome e extensão mínimos:** `A0` e `.a0` ocupam **2 bytes** em ASCII (`A` = AI / abstração; `0` = custo e camada zero).
- **Apenas 2 camadas oficiais:** `ASCII micro` (código real salvo no disco) e `Auditoria Humana` (explicação automática em português).

## Resultados reais (v0.3–v0.8)

Benchmark processando **10 milhões de vendas** (80 MB em memória: filtrar `> 100`, multiplicar por `1.1`, somar tudo):

| Linguagem / Versão | Tempo (4 núcleos, exceto v0.4) | Comparação vs Python |
| --- | --- | --- |
| Python (1 linha) | 523,4 ms – 578,8 ms | Referência |
| A0 v0.4 (1 núcleo, *loop fusion*) | 12,642 ms | 43,6× mais rápida |
| A0 v0.5 (4 núcleos, *branchless*) | 10,077 ms | 51,9× mais rápida |
| A0 v0.6 (ASCII micro, 4 núcleos) | 8,447 ms | 68,5× mais rápida |
| A0 v0.7 (com `t2=t*2` e `?/:`) | 7,173 ms | — |
| A0 v0.8 (função `$taxa` + `@(3)`) | 9,590 ms | — |

Tamanho exato da expressão paralela (`> 100`, `* 1.1`, soma) em UTF-8:

| Linguagem | Tamanho (bytes) |
| --- | --- |
| C (OpenMP) | 167 B |
| Rust (Rayon) | 103 B |
| Python (1 linha) | 47 B |
| A0 ASCII puro | 34 B |
| **A0 ASCII micro** | **22 B** |

*(Em `demo8.a0` completo — função, 10 milhões de números em paralelo, chamada e laço `@(3)` — o arquivo inteiro tem **122 bytes**.)*

## Exemplo (`demo8.a0`)

**Camada 1 — `ASCII micro` (122 bytes):**
```a0
$taxa(x,p){~x*p} ^{"A0 v0.8"->titulo v=seq(10000000) t=v|>(>100)*>(*1.1)+ r=taxa(t,0.15) t->tela r->tela @(3){"OK"->tela}}
```

**Camada 2 — `Auditoria Humana` (gerada automaticamente pelo `a0.py`):**
```text
[FUNÇÃO `taxa(x, p)`]
  1. Retornar `x * p`
[BLOCO 1 — MODO ALTO]
  1. Enviar texto para titulo: "A0 v0.8"
  2. Criar lista contígua `v` com 10.000.000 números
  3. Esteira paralela em `t`: `v` → filtrar (v > 100) → * 1.1 → somar
  4. Chamar função `taxa(t, 0.15)` e guardar em `r`
  5. Mostrar valor de `t` na tela
  6. Mostrar valor de `r` na tela
  7. Repetir 3 vezes:
      1. Enviar texto para tela: "OK"
```

## Guia rápido para IAs (Spec v0.8)

Use apenas ASCII. Espaços e quebras de linha são opcionais entre símbolos (obrigatórios apenas para separar duas palavras seguidas).

- **Blocos:** `^{ ... }` (modo alto) e `v{ ... }` (modo baixo).
- **Comentários:** `// até o fim da linha`.
- **Saídas:** `"texto"->tela`, `"texto"->titulo`, `"texto"->erro`, `variavel->tela`.
- **Números e contas:** `x=10`, `y=x*2` (operadores: `+`, `-`, `*`, `/`).
- **Listas e esteira paralela:**
  - `v=seq(N)` cria lista contígua de `N` números (`double`).
  - `t=v|>(>LIM)*>(*FAT)+` executa filtro (`>` ou `<`), multiplicação e soma em uma única passada (*loop fusion*, *branchless* e OpenMP paralelo para `N >= 50000`).
- **Condições:** `?(var OP num){ ... }:{ ... }` (`OP`: `>`, `<`, `==`, `!=`, `>=`, `<=`; senão `:{ ... }` opcional).
- **Laços:** `@(N){ ... }` repete o bloco `N` vezes.
- **Funções:** `$nome(a,b){ ~a*b }` define função; `r=nome(x,y)` chama e guarda o retorno.
- **Erros:** o compilador retorna JSON com `erro`, `linha`, `coluna`, `motivo` e `como_corrigir`.

## Como executar

Requisitos: **Python 3** e **GCC** (no Windows, ex.: WinLibs via `winget install -e --id BrechtSanders.WinLibs.POSIX.UCRT`).

```bash
python a0.py demo8.a0
```

O comando exibe a camada ASCII micro, a auditoria humana, gera `saida.c`, compila `saida.exe` com `-O3 -march=native -fopenmp` e executa o programa nativo.
