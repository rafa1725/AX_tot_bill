# app.py : 영수증 가계부 3단계 (정산한 영수증을 고쳐서 저장하고, 월별 예산과 남은 예산을 보여줌)
import json
import os
import re
import tempfile
from datetime import date

import gradio as gr
from PIL import Image, ImageOps  # 사진 키우기용 (Gradio와 함께 설치됨)
from llm import ask_image  # 사진과 함께 질문하는 함수

LEDGER_FILE = "ledger.json"  # 저장한 영수증과 월별 예산이 들어가는 파일

# ask_image는 역할(system)을 따로 받지 않으므로, 역할과 규칙을 질문 글에 함께 넣음
# 표와 합계를 파이썬이 만들기 위해, 답변을 JSON으로 받음
PROMPT = (
    "너는 영수증 사진을 읽고 구매 목록을 정리해 주는 비서야. "
    "사진 속 영수증을 읽고 아래 JSON 형식으로만 답해. 설명이나 다른 글은 쓰지 마. "
    '{"date": "YYYY-MM-DD", "items": [{"name": "품목", "count": 갯수(숫자), "price": 금액(숫자)}], '
    '"printed_total": 영수증에 인쇄된 합계 금액(숫자)} '
    "규칙 : price는 그 품목 줄에 적힌 금액이고, 쉼표와 '원'은 빼고 숫자만 써. "
    "할인, 쿠폰, 에누리, 포인트 사용처럼 금액이 깎이는 줄(예 : '판촉/팝 할인 -420')도 items에 넣어. "
    "이때 name은 그 줄의 이름 그대로, count는 0, price는 마이너스 숫자(예 : -420)로 써. "
    "'합계수량/금액', 소계, 과세 매출, 부가세, 신용카드 줄은 품목이 아니니 items에 넣지 마. "
    "printed_total은 할인까지 반영해서 실제로 결제한 합계 금액이야. "
    "영수증에 없는 내용은 지어내지 말고, 갯수가 안 보이면 1로 써. "
    "합계가 안 보이면 printed_total은 null로, 날짜가 안 보이면 date는 null로 써. "
    "사진이 영수증이 아니면 items를 빈 목록 []으로 써. "
    "읽는 요령 : 글자가 작고 흐릴 수 있으니 한 줄씩 천천히 읽어. "
    "품목은 001, 002 처럼 번호로 시작하는 줄 하나가 한 품목이야. "
    "품목 이름 앞의 'P'나 '*'는 면세 표시이니 이름에서 빼고, 품목 아래 줄의 바코드 숫자(예 : *881..., 8801...)는 품목이 아니니 무시해. "
    "한 줄 끝에 있는 숫자 3개는 순서대로 단가, 수량, 금액이야. "
    "한글 품목 이름은 실제 마트에서 파는 상품 이름처럼 자연스럽게 읽어."
)


# ---------- 사진 키우기 ----------
def enlarge_image(image_path):
    # 작은 사진은 가로 1000픽셀 정도로 키우고 또렷하게 만든 뒤, 임시 파일로 저장해서 경로를 돌려줌
    try:
        img = Image.open(image_path).convert("RGB")
        if img.width < 1000:
            scale = 1000 / img.width
            img = img.resize((1000, int(img.height * scale)), Image.LANCZOS)
        img = ImageOps.autocontrast(img)                     # 글자가 더 진하게 보이도록
        temp_path = os.path.join(tempfile.gettempdir(), "receipt_enlarged.jpg")
        img.save(temp_path, quality=90)   # JPEG로 저장해야 파일이 작아짐
        return temp_path
    except Exception:                                        # 실패하면 원래 사진 그대로 사용
        return image_path


# ---------- 저장 파일 읽기/쓰기 ----------
def load_ledger():
    if not os.path.exists(LEDGER_FILE):
        return {"budgets": {}, "receipts": []}
    try:
        with open(LEDGER_FILE, encoding="utf-8") as f:
            return json.load(f)
    except ValueError:                      # 파일이 깨졌으면 빈 가계부로 시작
        return {"budgets": {}, "receipts": []}


def save_ledger(ledger):
    with open(LEDGER_FILE, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=2)


# ---------- 영수증 정산 (2단계) ----------
def to_number(value):
    # "1,350원", "-420", "▲420", "(420)", "420-" 같은 글자도 숫자로 바꿈 (못 바꾸면 0)
    text = str(value).replace(",", "").replace("원", "").replace("₩", "").replace("\u2212", "-").strip()
    negative = text.startswith(("-", "▲", "△", "(")) or text.endswith("-")
    text = text.strip("-▲△() ")
    try:
        number = int(float(text))
    except ValueError:
        return 0
    return -abs(number) if negative else number


def make_result(answer):
    # LLM 답변(JSON)을 (안내 글, 날짜, 표 데이터)로 바꿈. 표를 못 만들면 표 데이터는 None
    try:
        text = answer[answer.index("{"): answer.rindex("}") + 1]  # JSON 부분만 잘라냄
        data = json.loads(text)
        items = data["items"]
    except (ValueError, KeyError, TypeError):
        return None, "", None
    if not items:
        return "영수증이 아니거나 읽을 수 있는 품목이 없어요.", "", None

    # 고칠 수 있는 표에 들어갈 줄 : [품목, 갯수, 금액]
    rows = []
    for item in items:
        name = str(item.get("name", "확인 불가")).replace("|", "/")
        name = re.sub(r"^[P*]\s*(?=[가-힣])", "", name)   # 이름 앞의 면세 표시 P, * 지우기
        count, price = to_number(item.get("count", 1)), to_number(item.get("price", 0))
        if price < 0:
            count = 0                                   # 할인 줄은 갯수에 넣지 않음
        rows.append([name, count, price])
    total_price = sum(r[2] for r in rows)

    note = "읽은 내용이에요. **틀린 곳은 표와 날짜 칸을 직접 고친 뒤** '가계부에 저장'을 눌러 주세요."
    # 영수증에 인쇄된 합계와 비교해서 다르면 알려줌
    printed = data.get("printed_total")
    if printed is not None and to_number(printed) != total_price:
        note += f"\n\n⚠️ 영수증에 인쇄된 합계는 {to_number(printed):,}원인데, 읽은 금액의 합은 {total_price:,}원이에요. 사진과 비교해 보세요."

    # 영수증 날짜 (읽지 못했거나 형식이 이상하면 오늘 날짜)
    receipt_date = str(data.get("date") or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", receipt_date):
        receipt_date = date.today().isoformat()
    return note, receipt_date, rows


def settle_receipt(image_path):
    # (안내 글, 날짜, 표 데이터)를 돌려줌
    if image_path is None:
        return "영수증 사진을 먼저 올려 주세요.", "", []
    try:
        answer = ask_image(PROMPT, enlarge_image(image_path))   # 사진을 키워서 LLM에게 읽기 요청
    except Exception as e:                       # 서버 오류 등이 나도 화면이 멈추지 않게 함
        return f"오류가 났어요 : {e}", "", []
    note, receipt_date, rows = make_result(answer)
    if note is None:                             # JSON이 깨졌으면 답변 원문을 그대로 보여줌
        return "표로 만들지 못해서 답변 원문을 보여드려요.\n\n" + answer, "", []
    return note, receipt_date, rows or []


# ---------- 가계부 저장 + 월별 예산 (3단계) ----------
def month_summary(month):
    # 그 달의 예산, 사용 금액, 남은 예산을 글로 만듦
    ledger = load_ledger()
    used = sum(r["total_price"] for r in ledger["receipts"] if r["date"][:7] == month)
    count = sum(1 for r in ledger["receipts"] if r["date"][:7] == month)
    text = f"### {month} 가계부\n\n- 저장한 영수증 : {count}장\n- 사용한 금액 : {used:,}원\n"
    budget = ledger["budgets"].get(month)
    if budget is None:
        return text + "- 예산 : 아직 정하지 않았어요. 위 칸에 예산을 넣고 '예산 저장'을 눌러 보세요."
    left = budget - used
    text += f"- 예산 : {budget:,}원\n"
    if left >= 0:
        return text + f"- **남은 예산 : {left:,}원**"
    return text + f"- **예산을 {-left:,}원 넘었어요! ⚠️**"


def check_month(month):
    month = month.strip()
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        return "달은 2026-12 처럼 '연도-월' 형식으로 써 주세요."
    return month_summary(month)


def save_budget(month, budget):
    month = month.strip()
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        return "달은 2026-12 처럼 '연도-월' 형식으로 써 주세요."
    if budget is None or budget < 0:
        return "예산은 0 이상의 숫자로 써 주세요."
    ledger = load_ledger()
    ledger["budgets"][month] = int(budget)
    save_ledger(ledger)
    return month_summary(month)


def receipt_list():
    # 저장한 영수증을 번호와 함께 표(마크다운)로 보여줌
    receipts = load_ledger()["receipts"]
    if not receipts:
        return "저장한 영수증이 없어요."
    lines = ["| 번호 | 날짜 | 품목 | 갯수 | 금액 |", "|---:|---|---|---:|---:|"]
    for number, r in enumerate(receipts, start=1):
        first = r["items"][0]["name"] if r["items"] else "-"
        names = first if len(r["items"]) <= 1 else f"{first} 외 {len(r['items']) - 1}건"
        lines.append(f"| {number} | {r['date']} | {names} | {r['total_count']} | {r['total_price']:,}원 |")
    return "\n".join(lines)


def delete_receipt(number):
    # 번호로 영수증 한 장을 지움 (지우기 전에 ledger_backup.json으로 백업)
    ledger = load_ledger()
    if number is None or not 1 <= int(number) <= len(ledger["receipts"]):
        return "지울 영수증의 번호를 목록에서 보고 정확히 써 주세요.", gr.skip(), gr.skip(), gr.skip()
    with open("ledger_backup.json", "w", encoding="utf-8") as f:   # 실수로 지웠을 때 되살릴 수 있게 백업
        json.dump(ledger, f, ensure_ascii=False, indent=2)
    removed = ledger["receipts"].pop(int(number) - 1)
    save_ledger(ledger)
    month = removed["date"][:7]
    msg = f"🗑️ {number}번 영수증({removed['date']}, {removed['total_price']:,}원)을 지웠어요. (되돌리려면 ledger_backup.json 참고)"
    return msg, receipt_list(), month, month_summary(month)


def read_table(table):
    # 고칠 수 있는 표(데이터)를 품목 목록으로 바꿈. 이름도 금액도 없는 빈 줄은 건너뜀
    rows = table.values.tolist() if hasattr(table, "values") else (table or [])
    items = []
    for row in rows:
        name = "" if row[0] is None or str(row[0]) == "nan" else str(row[0]).strip()
        count, price = to_number(row[1]), to_number(row[2])
        if name or price:
            items.append({"name": name or "확인 불가", "count": count, "price": price})
    return items


def total_text(table):
    # 표 아래에 보여줄 총 갯수, 총금액 (표를 고칠 때마다 다시 계산됨)
    items = read_table(table)
    if not items:
        return ""
    return (f"**총 갯수 : {sum(i['count'] for i in items)}개, "
            f"총금액 : {sum(i['price'] for i in items):,}원**")


def save_receipt(receipt_date, table):
    # 고친 날짜와 표를 읽어서 합계를 다시 계산하고 가계부에 저장
    receipt_date = (receipt_date or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", receipt_date):
        return "날짜는 2026-12-21 처럼 '연도-월-일' 형식으로 써 주세요.", gr.skip(), gr.skip(), gr.skip(), gr.skip(), gr.skip()
    items = read_table(table)
    if not items:
        return "저장할 영수증이 없어요. 먼저 '영수증 정산'을 눌러 주세요.", gr.skip(), gr.skip(), gr.skip(), gr.skip(), gr.skip()

    record = {"date": receipt_date, "items": items,
              "total_count": sum(i["count"] for i in items),
              "total_price": sum(i["price"] for i in items)}
    ledger = load_ledger()
    ledger["receipts"].append(record)
    save_ledger(ledger)
    month = receipt_date[:7]
    msg = (f"✅ {receipt_date} 영수증을 저장했어요. "
           f"(총 {record['total_count']}개, {record['total_price']:,}원)")
    return msg, month, month_summary(month), "", [], receipt_list()   # 중복 저장을 막으려고 날짜와 표를 비움


# ---------- 화면 ----------
with gr.Blocks(title="영수증 가계부") as app:
    gr.Markdown("# 영수증 가계부\n영수증 사진을 올리고 '영수증 정산' 버튼을 누르세요.")
    image = gr.Image(type="filepath", label="영수증 사진")         # 이미지 올리는 칸
    button = gr.Button("영수증 정산")                               # 정산 버튼
    result = gr.Markdown()                                         # 안내 글 (합계가 다르면 경고)
    receipt_date = gr.Textbox(label="영수증 날짜 (고칠 수 있어요, 예 : 2026-12-21)")
    table = gr.Dataframe(                                          # 칸을 눌러서 직접 고칠 수 있는 표
        headers=["품목", "갯수", "금액"], datatype=["str", "number", "number"],
        column_count=(3, "fixed"), interactive=True, type="array", label="구매 목록 (고칠 수 있어요)")
    total_box = gr.Markdown()                                      # 총 갯수, 총금액
    save_button = gr.Button("가계부에 저장")                        # 저장 버튼
    save_msg = gr.Markdown()

    gr.Markdown("---\n## 월별 예산")
    with gr.Row():
        month = gr.Textbox(label="달 (예 : 2026-12)", value=date.today().strftime("%Y-%m"))
        budget = gr.Number(label="이번 달 예산 (원)", precision=0)
    with gr.Row():
        budget_button = gr.Button("예산 저장")
        view_button = gr.Button("남은 예산 보기")
    summary = gr.Markdown(value=month_summary(date.today().strftime("%Y-%m")))

    table.change(total_text, inputs=table, outputs=total_box)   # 표가 바뀌면 합계를 다시 계산
    gr.Markdown("---\n## 저장한 영수증")
    receipts_box = gr.Markdown(value=receipt_list())
    with gr.Row():
        delete_number = gr.Number(label="지울 영수증 번호", precision=0)
        delete_button = gr.Button("선택한 영수증 삭제")
    delete_msg = gr.Markdown()

    button.click(settle_receipt, inputs=image, outputs=[result, receipt_date, table])
    save_button.click(save_receipt, inputs=[receipt_date, table],
                      outputs=[save_msg, month, summary, receipt_date, table, receipts_box])
    delete_button.click(delete_receipt, inputs=delete_number,
                        outputs=[delete_msg, receipts_box, month, summary])
    app.load(receipt_list, outputs=receipts_box)   # 화면을 열 때마다 최신 목록으로
    budget_button.click(save_budget, inputs=[month, budget], outputs=summary)
    view_button.click(check_month, inputs=month, outputs=summary)

if __name__ == "__main__":
    app.launch(inbrowser=True)  # 브라우저가 자동으로 열림
