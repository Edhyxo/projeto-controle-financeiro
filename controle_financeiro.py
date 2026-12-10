#!/usr/bin/env python3
"""
Sistema de Controle Financeiro
------------------------------
CLI simples com SQLite (somente biblioteca padrão do Python 3.8+).

Uso rápido:
    python controle_financeiro.py            # menu interativo
    python controle_financeiro.py saldo      # saldo geral
    python controle_financeiro.py resumo 2026-12
"""
import csv
import sqlite3
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

DB_PATH = Path(__file__).with_name("financas.db")
CATEGORIAS_PADRAO = {
    "receita": ["Salário", "Freelance", "Investimentos", "Outros"],
    "despesa": ["Moradia", "Alimentação", "Transporte", "Saúde",
                "Lazer", "Educação", "Contas", "Outros"],
}


# ---------- Utilidades ----------
def brl(centavos: int) -> str:
    """Formata centavos como R$ 1.234,56"""
    sinal = "-" if centavos < 0 else ""
    valor = abs(centavos)
    reais, cent = divmod(valor, 100)
    return f"{sinal}R$ {reais:,}".replace(",", ".") + f",{cent:02d}"


def ler_valor(texto: str) -> int:
    """Converte '1.234,56' ou '1234.56' em centavos (int)."""
    t = texto.strip().replace("R$", "").replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        v = Decimal(t)
    except InvalidOperation:
        raise ValueError("Valor inválido.")
    if v <= 0:
        raise ValueError("O valor deve ser maior que zero.")
    return int((v * 100).quantize(Decimal("1")))


def ler_data(texto: str) -> str:
    """Aceita AAAA-MM-DD ou DD/MM/AAAA; vazio = hoje. Retorna ISO."""
    texto = texto.strip()
    if not texto:
        return date.today().isoformat()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texto, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError("Data inválida. Use DD/MM/AAAA ou AAAA-MM-DD.")


def data_br(iso: str) -> str:
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%d/%m/%Y")


# ---------- Banco de dados ----------
class Banco:
    def __init__(self, caminho=DB_PATH):
        self.con = sqlite3.connect(caminho)
        self.con.row_factory = sqlite3.Row
        self._criar_tabelas()

    def _criar_tabelas(self):
        self.con.executescript("""
        CREATE TABLE IF NOT EXISTS categorias (
            id INTEGER PRIMARY KEY,
            nome TEXT NOT NULL,
            tipo TEXT NOT NULL CHECK (tipo IN ('receita','despesa')),
            UNIQUE (nome, tipo)
        );
        CREATE TABLE IF NOT EXISTS transacoes (
            id INTEGER PRIMARY KEY,
            data TEXT NOT NULL,
            tipo TEXT NOT NULL CHECK (tipo IN ('receita','despesa')),
            categoria_id INTEGER NOT NULL REFERENCES categorias(id),
            descricao TEXT NOT NULL,
            valor INTEGER NOT NULL CHECK (valor > 0)  -- em centavos
        );
        CREATE TABLE IF NOT EXISTS orcamentos (
            categoria_id INTEGER PRIMARY KEY REFERENCES categorias(id),
            limite INTEGER NOT NULL CHECK (limite > 0)  -- mensal, em centavos
        );
        """)
        for tipo, nomes in CATEGORIAS_PADRAO.items():
            for nome in nomes:
                self.con.execute(
                    "INSERT OR IGNORE INTO categorias (nome, tipo) VALUES (?, ?)",
                    (nome, tipo))
        self.con.commit()

    # categorias
    def categorias(self, tipo):
        return self.con.execute(
            "SELECT * FROM categorias WHERE tipo = ? ORDER BY nome", (tipo,)
        ).fetchall()

    def nova_categoria(self, nome, tipo):
        self.con.execute("INSERT INTO categorias (nome, tipo) VALUES (?, ?)", (nome, tipo))
        self.con.commit()

    # transações
    def adicionar(self, data, tipo, categoria_id, descricao, valor):
        cur = self.con.execute(
            "INSERT INTO transacoes (data, tipo, categoria_id, descricao, valor) "
            "VALUES (?, ?, ?, ?, ?)", (data, tipo, categoria_id, descricao, valor))
        self.con.commit()
        return cur.lastrowid

    def remover(self, id_):
        cur = self.con.execute("DELETE FROM transacoes WHERE id = ?", (id_,))
        self.con.commit()
        return cur.rowcount > 0

    def listar(self, mes=None, limite=50):
        sql = ("SELECT t.*, c.nome AS categoria FROM transacoes t "
               "JOIN categorias c ON c.id = t.categoria_id ")
        params = []
        if mes:
            sql += "WHERE substr(t.data, 1, 7) = ? "
            params.append(mes)
        sql += "ORDER BY t.data DESC, t.id DESC LIMIT ?"
        params.append(limite)
        return self.con.execute(sql, params).fetchall()

    def totais(self, mes=None):
        sql = "SELECT tipo, COALESCE(SUM(valor), 0) AS total FROM transacoes "
        params = []
        if mes:
            sql += "WHERE substr(data, 1, 7) = ? "
            params.append(mes)
        sql += "GROUP BY tipo"
        t = {"receita": 0, "despesa": 0}
        for r in self.con.execute(sql, params):
            t[r["tipo"]] = r["total"]
        return t

    def por_categoria(self, mes, tipo="despesa"):
        return self.con.execute(
            "SELECT c.nome, c.id, SUM(t.valor) AS total FROM transacoes t "
            "JOIN categorias c ON c.id = t.categoria_id "
            "WHERE t.tipo = ? AND substr(t.data, 1, 7) = ? "
            "GROUP BY c.id ORDER BY total DESC", (tipo, mes)).fetchall()

    # orçamentos
    def definir_orcamento(self, categoria_id, limite):
        self.con.execute(
            "INSERT INTO orcamentos (categoria_id, limite) VALUES (?, ?) "
            "ON CONFLICT(categoria_id) DO UPDATE SET limite = excluded.limite",
            (categoria_id, limite))
        self.con.commit()

    def orcamentos_do_mes(self, mes):
        return self.con.execute(
            "SELECT c.nome, o.limite, "
            "COALESCE((SELECT SUM(valor) FROM transacoes t "
            "          WHERE t.categoria_id = o.categoria_id AND t.tipo = 'despesa' "
            "          AND substr(t.data, 1, 7) = ?), 0) AS gasto "
            "FROM orcamentos o JOIN categorias c ON c.id = o.categoria_id "
            "ORDER BY c.nome", (mes,)).fetchall()

    def exportar_csv(self, destino):
        linhas = self.con.execute(
            "SELECT t.id, t.data, t.tipo, c.nome AS categoria, t.descricao, t.valor "
            "FROM transacoes t JOIN categorias c ON c.id = t.categoria_id "
            "ORDER BY t.data, t.id").fetchall()
        with open(destino, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["id", "data", "tipo", "categoria", "descricao", "valor"])
            for r in linhas:
                w.writerow([r["id"], data_br(r["data"]), r["tipo"], r["categoria"],
                            r["descricao"], f"{r['valor'] / 100:.2f}".replace(".", ",")])
        return len(linhas)


# ---------- Interface ----------
def escolher_categoria(banco, tipo):
    cats = banco.categorias(tipo)
    for i, c in enumerate(cats, 1):
        print(f"  {i}. {c['nome']}")
    print(f"  {len(cats) + 1}. + Nova categoria")
    while True:
        try:
            n = int(input("Categoria: "))
            if 1 <= n <= len(cats):
                return cats[n - 1]["id"]
            if n == len(cats) + 1:
                nome = input("Nome da nova categoria: ").strip()
                if nome:
                    try:
                        banco.nova_categoria(nome, tipo)
                    except sqlite3.IntegrityError:
                        print("Essa categoria já existe.")
                    return escolher_categoria(banco, tipo)
        except ValueError:
            pass
        print("Opção inválida.")


def cmd_adicionar(banco, tipo):
    try:
        data = ler_data(input("Data (vazio = hoje): "))
        descricao = input("Descrição: ").strip() or "(sem descrição)"
        valor = ler_valor(input("Valor (ex: 1.234,56): "))
    except ValueError as e:
        print(f"Erro: {e}")
        return
    cat = escolher_categoria(banco, tipo)
    id_ = banco.adicionar(data, tipo, cat, descricao, valor)
    print(f"✔ {tipo.capitalize()} #{id_} registrada: {brl(valor)}")


def mostrar_lista(banco, mes=None):
    linhas = banco.listar(mes)
    if not linhas:
        print("Nenhum lançamento encontrado.")
        return
    print(f"\n{'ID':>4}  {'Data':<10}  {'Categoria':<14} {'Descrição':<28} {'Valor':>14}")
    print("-" * 76)
    for r in linhas:
        v = r["valor"] if r["tipo"] == "receita" else -r["valor"]
        print(f"{r['id']:>4}  {data_br(r['data']):<10}  {r['categoria'][:14]:<14} "
              f"{r['descricao'][:28]:<28} {brl(v):>14}")


def mostrar_saldo(banco, mes=None):
    t = banco.totais(mes)
    titulo = f"Mês {mes}" if mes else "Geral"
    print(f"\n=== Saldo — {titulo} ===")
    print(f"Receitas: {brl(t['receita']):>16}")
    print(f"Despesas: {brl(t['despesa']):>16}")
    print(f"Saldo:    {brl(t['receita'] - t['despesa']):>16}")


def mostrar_resumo(banco, mes):
    mostrar_saldo(banco, mes)
    gastos = banco.por_categoria(mes)
    total = sum(r["total"] for r in gastos)
    if gastos:
        print("\nDespesas por categoria:")
        for r in gastos:
            pct = r["total"] / total * 100
            barra = "█" * int(pct / 4)
            print(f"  {r['nome']:<14} {brl(r['total']):>14} {pct:5.1f}% {barra}")
    orc = banco.orcamentos_do_mes(mes)
    if orc:
        print("\nOrçamentos:")
        for r in orc:
            uso = r["gasto"] / r["limite"] * 100
            alerta = "  ⚠ ESTOURADO" if uso > 100 else ("  ⚠ perto do limite" if uso >= 80 else "")
            print(f"  {r['nome']:<14} {brl(r['gasto'])} / {brl(r['limite'])} ({uso:.0f}%){alerta}")


def cmd_orcamento(banco):
    try:
        cat = escolher_categoria(banco, "despesa")
        limite = ler_valor(input("Limite mensal: "))
    except ValueError as e:
        print(f"Erro: {e}")
        return
    banco.definir_orcamento(cat, limite)
    print(f"✔ Orçamento definido: {brl(limite)}/mês")


def mes_atual():
    return date.today().strftime("%Y-%m")


def pedir_mes():
    m = input(f"Mês (AAAA-MM, vazio = {mes_atual()}): ").strip() or mes_atual()
    try:
        datetime.strptime(m, "%Y-%m")
    except ValueError:
        print("Mês inválido.")
        return None
    return m


MENU = """
===== CONTROLE FINANCEIRO =====
 1. Adicionar receita
 2. Adicionar despesa
 3. Listar lançamentos
 4. Saldo geral
 5. Resumo do mês
 6. Definir orçamento de categoria
 7. Remover lançamento
 8. Exportar CSV
 0. Sair
"""


def menu(banco):
    while True:
        print(MENU)
        op = input("Escolha: ").strip()
        if op == "1":
            cmd_adicionar(banco, "receita")
        elif op == "2":
            cmd_adicionar(banco, "despesa")
        elif op == "3":
            m = input("Filtrar por mês AAAA-MM (vazio = todos): ").strip() or None
            mostrar_lista(banco, m)
        elif op == "4":
            mostrar_saldo(banco)
        elif op == "5":
            if (m := pedir_mes()):
                mostrar_resumo(banco, m)
        elif op == "6":
            cmd_orcamento(banco)
        elif op == "7":
            try:
                ok = banco.remover(int(input("ID do lançamento: ")))
                print("✔ Removido." if ok else "ID não encontrado.")
            except ValueError:
                print("ID inválido.")
        elif op == "8":
            destino = input("Arquivo (vazio = lancamentos.csv): ").strip() or "lancamentos.csv"
            print(f"✔ {banco.exportar_csv(destino)} lançamentos exportados para {destino}")
        elif op == "0":
            print("Até logo!")
            break
        else:
            print("Opção inválida.")


def main():
    banco = Banco()
    args = sys.argv[1:]
    if not args:
        try:
            menu(banco)
        except (KeyboardInterrupt, EOFError):
            print("\nAté logo!")
    elif args[0] == "saldo":
        mostrar_saldo(banco, args[1] if len(args) > 1 else None)
    elif args[0] == "listar":
        mostrar_lista(banco, args[1] if len(args) > 1 else None)
    elif args[0] == "resumo":
        mostrar_resumo(banco, args[1] if len(args) > 1 else mes_atual())
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
