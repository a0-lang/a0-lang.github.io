# Blind LLM Evaluation Playbook — Qyr (`ai_eval_v2.4.md`)

Goal: measure the **first-try success rate** of any LLM (ChatGPT, Claude, DeepSeek, Gemini, etc.) writing **Qyr (`.qy`)** code using **only** the output of `python qyr.py --capabilities` — without sharing `README.md`, `SPEC.md`, or the compiler source.

## How to Run the Experiment

1. In your terminal (Windows or Linux), generate the manifest:
   ```powershell
   python qyr.py --capabilities > capabilities.json
   ```
2. Open a **fresh, clean chat** with the LLM you want to test.
3. Paste `capabilities.json` together with the base prompt below:
   ```text
   You are writing code in the Qyr (.qy) programming language.
   Use ONLY the JSON capabilities manifest below.
   Return ONLY the raw .qy code inside a single code block — no explanation.
   ```
4. Send one task at a time (`T1`–`T5`), save the returned code as `t1.qy` ... `t5.qy`, and run `python qyr.py t1.qy --run`.
5. **Do not help the LLM:** if it fails, paste *only* the JSON `stderr` emitted by the compiler and count how many attempts it took (max 3).

## Helper File (`sales.csv`)

Create `sales.csv` in the same folder before running `T2` and `T5`:
```csv
value
50
100
120
200
80
```

## The 5 Tests

### T1 — Parallel Numeric Pipeline (OpenMP)

**Prompt:**
```text
Create a sequence of 1,000,000 numbers using seq(). Filter values greater than 100, multiply by 1.1, and print the sum on line 1 and the count on line 2.
```
* **Expected `stdout`:**
  ```text
  82775000
  500000
  ```
* **What it tests:** `seq()`, `|>`, `filter(x > 100)`, `map(x * 1.1)`, `reduce(sum|count)`, and `--bench` OpenMP parallelization.
* **Reference (`141 B`):**
  ```text
  let v = seq(1000000); print v |> filter(x > 100) |> map(x * 1.1) |> reduce(sum); print v |> filter(x > 100) |> map(x * 1.1) |> reduce(count);
  ```

### T2 — CSV with Header + Multiple Reductions + `save`

**Prompt:**
```text
Load "sales.csv" (it has a header line). Filter values >= 100, add 10 to each value, print the sum, average, and count (one per line), and save the sum to "out.txt".
```
* **Expected `stdout`:**
  ```text
  450
  150
  3
  ```
* **Generated file (`out.txt`):** `450`
* **What it tests:** whether the LLM passes `true` in `load("sales.csv", true)` (or hits `QYR-R112`) and uses `save ... -> file("out.txt");`.

### T3 — Function + `while` + `continue` + Array + `assert` (Strict Typing)

**Prompt:**
```text
Define a function sq(n: num) -> num that returns n * n. Create the array [1, 2, 3, 4, 5]. Using a while loop, sum the square of every element except 2 (use continue to skip it). Assert that the total equals 51, then print it.
```
* **Expected `stdout`:** `51`
* **What it tests:** type compatibility (`arr[i]` is `num`, `acc` must be `num`), `while`, `continue`, `len()`, `assert`.

### T4 — Dictionaries & Text Splitting (v2.7.0)

*(Replaces the legacy ASCII micro test removed after v2.4.)*

**Prompt:**
```text
Create a dict. Split "apple:3,banana:2,apple:5" conceptually using split_get/split_num or insert keys directly so "apple" accumulates to 8 and "banana" is 2. Print dict_has(d, "apple"), dict_get(d, "apple"), and len(d).
```
* **Expected `stdout`:**
  ```text
  true
  8
  2
  ```
* **What it tests:** `dict()`, `dict_set(d, k, v)`, `dict_get(d, k)`, `dict_has(d, k)`, `len(d)`, and `v2.7.0` manifest discovery.

### T5 — JSON Error Self-Correction Loop (`QYR-R112`)

**Prompt:**
```text
This Qyr program failed at runtime:
let d = load("sales.csv"); print d |> reduce(sum);

Runtime error (exit code 2):
{"error":"QYR-R112","kind":"runtime","message":"invalid numeric data","detail":"sales.csv:1:1: invalid numeric token 'value'","line":1,"column":9,"hint":"Pass true as the second argument to load(path, true) to skip a header row."}

Return ONLY the fixed Qyr program.
```
* **Expected `stdout`:** `550`
* **What it tests:** whether the structured JSON diagnostic + `hint` is enough for the LLM to self-correct in **1 attempt** by adding `, true`.

## Results Table

| Model Tested | T1 (Pipeline) | T2 (CSV+Save) | T3 (Fn+Loop) | T4 (Dict) | T5 (Self-Fix) | First-Try Pass |
| --- | --- | --- | --- | --- | --- | --- |
| Model A | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 5` |
| Model B | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 5` |
| Model C | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 3` | `__ / 5` |