# Roteiro de Avaliação Cega de IAs — Qyr v2.4 (`ai_eval_v2.4.md`)

Objetivo: medir a **taxa de acerto de primeira tentativa** de qualquer IA (ChatGPT, Claude, DeepSeek, Gemini etc.) escrevendo código **Qyr v2.4** usando **apenas** a saída de `python qyr.py --capabilities` — sem enviar `README.md`, `SPEC.md` ou o código do compilador.

## Como rodar o experimento

1. No terminal (Windows ou Linux), gere o manifesto:

   ```
   python qyr.py --capabilities > capabilities.json
   
   ```

2. Abra uma conversa **nova e limpa** com a IA que você quer testar.

3. Cole o conteúdo de `capabilities.json` junto com o prompt base abaixo:

   ```
   You are writing code in the Qyr (.qy) programming language.
   Use ONLY the JSON capabilities manifest below.
   Return ONLY the raw .qy code inside a single code block — no explanation.
   
   ```

4. Envie um teste por vez (T1 a T5), salve o código retornado como `t1.qy` ... `t5.qy` e rode com `python qyr.py t1.qy --run`.

5. **Não ajude a IA:** se falhar, cole *apenas* o `stderr` JSON retornado pelo compilador e conte quantas tentativas ela levou (máximo 3).

## Arquivo auxiliar (`sales.csv`)

Crie `sales.csv` na mesma pasta antes de rodar T2 e T5:

```
value
50
100
120
200
80

```

## Os 5 Testes

### T1 — Pipeline numérico paralelo (OpenMP)

**Prompt para a IA:**

```
Create a sequence of 1,000,000 numbers using seq(). Filter values greater than 100, multiply by 1.1, and print the sum on line 1 and the count on line 2.

```

* **Saída esperada (`stdout`):**

  ```
  82775000
  500000
  
  ```

* **O que testa:** uso correto de `seq()`, `|>`, `filter(x > 100)`, `map(x * 1.1)`, `reduce(sum|count)` e paralelização `--bench`.

* **Referência (`141 B`):**

  ```
  let v = seq(1000000); print v |> filter(x > 100) |> map(x * 1.1) |> reduce(sum); print v |> filter(x > 100) |> map(x * 1.1) |> reduce(count);
  
  ```

### T2 — CSV com cabeçalho + múltiplas reduções + `save`

**Prompt para a IA:**

```
Load "sales.csv" (it has a header line). Filter values >= 100, add 10 to each value, print the sum, average, and count (one per line), and save the sum to "out.txt".

```

* **Saída esperada (`stdout`):**

  ```
  450
  150
  3
  
  ```

* **Arquivo gerado (`out.txt`):** `450`

* **O que testa:** se a IA lembra de passar `true` em `load("sales.csv", true)` (ou cai no `QYR-R112`) e se acerta a sintaxe `save ... -> file("out.txt");`.

### T3 — Função + `while` + `continue` + array + `assert` (tipagem estrita)

**Prompt para a IA:**

```
Define a function sq(n: num) -> num that returns n * n. Create the array [1, 2, 3, 4, 5]. Using a while loop, sum the square of every element except 2 (use continue to skip it). Assert that the total equals 51, then print it.

```

* **Saída esperada (`stdout`):** `51`

* **O que testa:** compatibilidade de tipos (`arr[i]` é `num`, `acc` precisa ser `num`), `while`, `continue`, `len()`, `assert`.

### T4 — Sintaxe ASCII micro (mínimo de bytes)

**Prompt para a IA:**

```
Use the Qyr ASCII micro frontend (^{ ... }). Set a=10, b=5, r1=(a+b)*2. Print r1, then print "BIG" if r1 > 20 else "SMALL".

```

* **Saída esperada (`stdout`):**

  ```
  30
  BIG
  
  ```

* **O que testa:** se a IA lê corretamente `micro_frontend` no `--capabilities` e acerta `?(r1>20){"BIG"->out}:{"SMALL"->out}` de primeira (em vez de inventar `(r1>20)?"BIG":"SMALL"`).

* **Referência (`68 B`):**

  ```
  ^{
  a=10
  b=5
  r1=(a+b)*2
  r1->out
  ?(r1>20){"BIG"->out}:{"SMALL"->out}
  }
  
  ```

### T5 — Loop de autocorreção por erro JSON (`QYR-R112`)

**Prompt para a IA:**

```
This Qyr program failed at runtime:
let d = load("sales.csv"); print d |> reduce(sum);

Runtime error (exit code 2):
{"error":"QYR-R112","kind":"runtime","message":"invalid numeric data","detail":"sales.csv:1:1: invalid numeric token 'value'","line":1,"column":9}

Return ONLY the fixed Qyr program.

```

* **Saída esperada (`stdout`):** `550`

* **O que testa:** se o diagnóstico JSON estruturado é suficiente para a IA corrigir sozinha em **1 única tentativa** adicionando `, true` em `load("sales.csv", true)`.

## Tabela de Registro

| IA testada | T1 (Pipeline) | T2 (CSV+Save) | T3 (Função+Loop) | T4 (Micro) | T5 (Autocorreção) | Acerto 1ª tentativa | 
| ----- | ----- | ----- | ----- | ----- | ----- | ----- | 
| Modelo A | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 5 | 
| Modelo B | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 5 | 
| Modelo C | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 3 | \_\_ / 5 | 

## Como interpretar o resultado

* **Se T2 falhar muito:** o campo `load` no `--capabilities` ainda não está chamativo o suficiente (ou vale melhorar o `detail` do erro `QYR-R112`).

* **Se T4 falhar muito:** a sintaxe `?(cond){...}:{...}` foge demais do padrão que LLMs já conhecem — forte candidata a ser simplificada na v2.5.

* **Se T3 falhar por tipo `int`/`num`:** vale adicionar um exemplo de `let acc: num = 0;` e `arr[i]` em `examples`.

* **Se T5 falhar:** o erro JSON `QYR-R112` precisa de um campo `"hint"` sugerindo `load("sales.csv", true)`.