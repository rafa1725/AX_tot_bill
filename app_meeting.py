# app.py : 회의록 요약기 (메모/txt → 요약 + 참석자별 의견 표, 화면과 PDF가 같은 양식)
import os
import tempfile
from datetime import date

import gradio as gr
from xml.sax.saxutils import escape                          # 화면/PDF 글에 들어가면 안 되는 기호 처리
from reportlab.lib import colors                             # PDF 라이브러리(reportlab) 부품들
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
from llm import ask_role  # 역할(system)을 정하고 질문하는 함수

# LLM에게 줄 역할 : 어떤 일을 어떤 형식으로 할지 알려줌
ROLE = (
    "너는 회의록을 깔끔하게 정리해 주는 비서야. "
    "사용자가 준 회의 메모를 한국어로 정리해. "
    "메모에 없는 내용은 지어내지 말고, 원인이나 이유를 추측해서 단정하지 마. "
    "답변은 아래 순서대로 마크다운 형식으로 써. "
    "0) 맨 첫 줄은 '# 회의록 (날짜)' 형식으로 쓰고, 날짜는 메모에 적힌 회의 날짜를 그대로 써. "
    "메모에 날짜가 없으면 오늘 날짜인 {today}를 써. "
    "그 다음 줄은 '**회의 제목** : 제목' 형식으로 써. 제목은 메모에 있으면 그대로 쓰고, 없으면 내용을 보고 짧게 지어. "
    "그 다음 줄은 '**참석자** : 이름 직급, 이름 직급' 형식으로 써. 메모에 참석자 명단이 있으면 그 사람들을 모두 쓰고, "
    "직급은 메모에 있을 때만 써. 명단이 없으면 '언급 없음'이라고 써. "
    "1) '## 회의 요약' 제목 아래에 1. 2. 3. 번호를 붙여 3문장으로 요약. "
    "2) '## 참석자별 의견' 제목 아래에 메모에 이름이 나온 사람마다 '### 이름 직급' 형식으로 소제목을 써. 직급은 메모에 적혀 있을 때만 한 번 쓰고, 메모에 없으면 이름만 써(직급을 지어내지 마). "
    "각 사람 아래에는 반드시 아래 세 줄을 이 순서와 이 표현 그대로 써. "
    "- 의견 : (그 사람이 낸 의견) "
    "- 맡은 일 : (그 사람이 맡은 일) "
    "- 기한 : (맡은 일의 기한) "
    "해당 내용이 메모에 없으면 그 줄에 '언급 없음'이라고 써. "
    "중요한 단어(날짜, 숫자)는 **굵게** 표시해."
)

COLUMNS = ["이름", "의견", "맡은 일", "기한"]   # 참석자별 의견 표의 칸 이름


def read_file(path):
    # txt 파일 읽기 : 기본은 utf-8, 실패하면 윈도우 메모장 형식(cp949)으로 다시 시도
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except UnicodeDecodeError:
        with open(path, encoding="cp949") as f:
            return f.read()


def summarize(memo, file_path):
    # 파일이 올라와 있으면 파일 내용을 사용하고, 없으면 입력 칸의 글을 사용
    if file_path:
        try:
            memo = read_file(file_path)
        except Exception:
            return "파일을 읽을 수 없어요. 글자(txt) 파일인지 확인해 주세요."
    # 입력이 비어 있으면 LLM에 보내지 않고 안내만 함
    if not memo or not memo.strip():
        return "회의 메모를 입력하거나 txt 파일을 올려 주세요."
    try:
        today = date.today()                 # 메모에 날짜가 없을 때 쓸 오늘 날짜
        role = ROLE.replace("{today}", f"{today.year}년 {today.month}월 {today.day}일")
        return ask_role(role, memo)          # LLM에게 요약 요청
    except Exception as e:
        return f"오류가 났어요 ({type(e).__name__}). 잠시 후 다시 시도해 주세요."


def parse_minutes(text):
    # LLM이 쓴 마크다운을 항목별로 나누기 (화면과 PDF가 같이 사용)
    m = {"title": "회의록", "topic": "", "attendees": "", "summary": [], "people": []}
    section = ""                                       # 지금 읽고 있는 부분 : summary / people
    for line in text.replace("**", "").splitlines():   # ** 표시는 지우고 한 줄씩 읽기
        line = line.strip()
        if not line:
            continue
        value = line.replace("：", ":").partition(":")[2].strip()   # ':' 뒤의 내용
        if line.startswith("## 회의 요약"):
            section = "summary"
        elif line.startswith("## 참석자별 의견"):
            section = "people"
        elif line.startswith("# "):
            m["title"] = line[2:].strip()
        elif section == "" and line.startswith("회의 제목"):
            m["topic"] = value
        elif section == "" and line.startswith("참석자"):
            m["attendees"] = value
        elif section == "summary":
            m["summary"].append(line)
        elif section == "people" and line.startswith("### "):      # 새 사람 시작
            m["people"].append({"이름": line[4:].strip()})
        elif section == "people" and m["people"] and line.startswith("-"):   # '- 의견 : ...' 줄
            key = line.lstrip("- ").replace("：", ":").partition(":")[0].strip()
            # 표현이 조금 달라도(예 : 마감 기한, 할 일) 알맞은 칸에 넣기
            if "의견" in key:
                m["people"][-1]["의견"] = value
            elif "기한" in key or "마감" in key:
                m["people"][-1]["기한"] = value
            elif "일" in key or "담당" in key:
                m["people"][-1]["맡은 일"] = value
    return m


def render_html(m):
    # 화면에 보여줄 모양 만들기 (PDF와 같은 순서 : 제목 → 회의 제목 → 참석자 → 요약 → 표)
    cell = "border:1px solid #888; padding:6px 8px; vertical-align:top;"
    head = cell + " background:rgba(128,128,128,0.25); text-align:left;"
    out = f'<h2 style="text-align:center; margin:4px 0 12px">{escape(m["title"])}</h2>'
    out += f'<p style="font-size:1.4em; margin:6px 0">회의 제목 : {escape(m["topic"] or "언급 없음")}</p>'
    out += f'<p style="margin:4px 0 12px">참석자 : {escape(m["attendees"] or "언급 없음")}</p>'
    out += '<h3 style="margin:14px 0 6px">회의 요약</h3>'
    out += "".join(f'<p style="margin:3px 0">{escape(s)}</p>' for s in m["summary"])
    if m["people"]:
        out += '<h3 style="margin:14px 0 6px">참석자별 의견</h3>'
        out += '<table style="border-collapse:collapse; width:100%"><tr>'
        out += "".join(f'<th style="{head}">{c}</th>' for c in COLUMNS) + "</tr>"
        for p in m["people"]:
            out += "<tr>" + "".join(
                f'<td style="{cell}">{escape(p.get(c, "언급 없음"))}</td>' for c in COLUMNS) + "</tr>"
        out += "</table>"
    return out


def run(memo, file_path):
    # 버튼을 눌렀을 때 : 요약을 만들어 화면용 모양 + 원문(PDF용)을 돌려줌
    text = summarize(memo, file_path)
    if "## 회의 요약" in text:
        return render_html(parse_minutes(text)), text
    return f"<p>{escape(text)}</p>", ""     # 안내/오류 문구는 그대로 보여주고, PDF용 원문은 비움


def find_font():
    # 한글이 나오는 글꼴 파일 찾기 (맥 / 윈도우 / 리눅스 순서로 확인)
    for path in ["/System/Library/Fonts/Supplemental/AppleGothic.ttf",
                 "C:/Windows/Fonts/malgun.ttf",
                 "/usr/share/fonts/truetype/nanum/NanumGothic.ttf"]:
        if os.path.exists(path):
            return path
    return None


def make_pdf(text):
    # 정리된 결과가 없으면 PDF를 만들지 않음
    if not text:
        gr.Warning("먼저 '정리하기'로 회의록을 만들어 주세요.")
        return None
    font = find_font()
    if font is None:
        gr.Warning("한글 글꼴을 찾지 못해 PDF를 만들 수 없어요.")
        return None
    m = parse_minutes(text)
    pdfmetrics.registerFont(TTFont("kor", font))      # 한글 글꼴 등록
    # 글자 크기별 모양(스타일)
    big = ParagraphStyle("big", fontName="kor", fontSize=20, leading=28, spaceAfter=8, alignment=TA_CENTER)   # 가운데 정렬
    topic = ParagraphStyle("topic", fontName="kor", fontSize=16, leading=24, spaceBefore=6, spaceAfter=4)   # 회의 제목(큰 글씨)
    mid = ParagraphStyle("mid", fontName="kor", fontSize=15, leading=22, spaceBefore=10, spaceAfter=4)
    body = ParagraphStyle("body", fontName="kor", fontSize=11, leading=17)
    cell = ParagraphStyle("cell", fontName="kor", fontSize=10, leading=15)   # 표 안의 글자
    parts = [
        Paragraph(escape(m["title"]), big),
        Paragraph("회의 제목 : " + escape(m["topic"] or "언급 없음"), topic),
        Paragraph("참석자 : " + escape(m["attendees"] or "언급 없음"), body),
        Paragraph("회의 요약", mid),
    ]
    parts += [Paragraph(escape(s), body) for s in m["summary"]]
    if m["people"]:                                    # 참석자별 의견을 표로 만들기
        parts.append(Paragraph("참석자별 의견", mid))
        rows = [[Paragraph(c, cell) for c in COLUMNS]]
        for p in m["people"]:
            rows.append([Paragraph(escape(p.get(c, "언급 없음")), cell) for c in COLUMNS])
        table = Table(rows, colWidths=[75, 150, 136, 90], repeatRows=1)   # 쪽이 넘어가도 제목 줄 반복
        table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),             # 칸 선
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),        # 제목 줄 배경색
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        parts.append(table)
    path = os.path.join(tempfile.mkdtemp(), "회의록.pdf")
    SimpleDocTemplate(path, pagesize=A4).build(parts)  # 길면 자동으로 다음 쪽으로 넘어감
    return path


# 화면 만들기 : 입력 칸, 버튼, 결과 칸
with gr.Blocks(title="회의록 요약기") as app:
    gr.Markdown("# 회의록 요약기\n회의 메모를 붙여넣거나 txt 파일을 올리고 버튼을 누르면 요약과 참석자별 의견을 정리해 줘요.")
    memo_box = gr.Textbox(label="회의 메모", lines=12, placeholder="여기에 회의 메모를 붙여넣으세요")
    file_box = gr.File(label="또는 txt 파일 올리기 (파일을 올리면 위 글상자보다 파일이 우선)",
                       file_types=[".txt"], type="filepath")
    button = gr.Button("정리하기", variant="primary")
    result_box = gr.HTML("<p><i>요약 결과가 여기에 표시돼요.</i></p>")   # PDF와 같은 양식으로 보여주는 칸
    raw_box = gr.State("")                                              # PDF를 만들 때 쓸 원문을 몰래 보관
    button.click(run, inputs=[memo_box, file_box], outputs=[result_box, raw_box])   # 버튼 → 요약 → 결과 칸
    pdf_button = gr.Button("PDF로 만들기")
    pdf_box = gr.File(label="PDF 파일 (눌러서 내려받기)")
    pdf_button.click(make_pdf, inputs=raw_box, outputs=pdf_box)                    # 보관한 원문 → PDF

app.launch(inbrowser=True)   # 브라우저가 자동으로 열림
