"""Build EML edge cases using the existing synthetic parser benchmark assets."""

from __future__ import annotations

import argparse
from email import policy
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


MIME_POLICY = policy.SMTP.clone(max_line_length=76)
PDF = ('application', 'pdf')
JPG = ('image', 'jpeg')
XLSX = ('application', 'vnd.openxmlformats-officedocument.spreadsheetml.sheet')
DOCX = ('application', 'vnd.openxmlformats-officedocument.wordprocessingml.document')
CSV = ('text', 'csv')
ZIP = ('application', 'zip')


def message(subject, ident, *, day=3, sender='field'):
    msg = EmailMessage(policy=MIME_POLICY)
    msg['From'] = f'{sender}@factory.example'
    msg['To'] = 'records@factory.example'
    msg['Date'] = f'{day:02} Dec 2026 10:15:00 +0900'
    msg['Message-ID'] = f'<edge-{ident}@factory.example>'
    msg['Subject'] = subject
    return msg


def attach(msg, data, content_type, name):
    msg.add_attachment(data, maintype=content_type[0], subtype=content_type[1], filename=name)


def wire_bytes(msg, ident):
    for index, part in enumerate(msg.walk(), start=1):
        if part.get_content_maintype() == 'multipart':
            part.set_boundary(f'edge-qa-{ident}-{index}')
    return msg.as_bytes(policy=MIME_POLICY)


def pack(files):
    payload = BytesIO()
    with ZipFile(payload, 'w', compression=ZIP_DEFLATED) as archive:
        for name, data in files:
            entry = ZipInfo(name, (2026, 12, 3, 10, 15, 0))
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
    return payload.getvalue()


def build_emails(inputs: Path):
    assets = {path.name.split('_', 1)[0]: path for path in inputs.iterdir() if path.is_file() and path.suffix != '.eml'}

    def original(ident):
        return assets[ident].read_bytes()

    def save(number, name, msg):
        (inputs / f'{number}_{name}.eml').write_bytes(wire_bytes(msg, number))

    msg = message('동부 운영팀 상장번호 정정 요청', '20', sender='awards')
    msg.set_content('동부 운영팀 상장번호를 본문 초안에 AW-26-00071로 적었습니다.\n'
                    '최종 대장에는 첨부 상장묶음 제1쪽에 인쇄된 번호를 사용하세요.\n'
                    '협력사 실사표는 별도 안건입니다.\n')
    attach(msg, original('04'), PDF, '동부 운영팀 포함_상장묶음.pdf')
    attach(msg, original('01'), XLSX, '협력사 실사표.xlsx')
    save('20', '본문초안과_PDF·엑셀첨부', msg)

    msg = message('입고 메일 / 본문에 삽입된 현장 명판', '21')
    msg.set_content('입고 기록 IMG-MAIL-035입니다. 본문 사진의 명판에서 설비 식별자를 확인하세요.\n')
    msg.add_alternative('<html lang="ko"><body><p>입고 기록 IMG-MAIL-035입니다.</p>'
                        '<img src="cid:asset-035@factory.example" alt="현장 장비 명판">'
                        '<p>본문 사진의 명판에서 설비 식별자를 확인하세요.</p></body></html>', subtype='html')
    html = msg.get_payload(1)
    html.add_related(original('13'), maintype='image', subtype='jpeg', cid='<asset-035@factory.example>',
                     disposition='inline', filename='본문설비명판.jpg')
    html.add_related(original('14'), maintype='image', subtype='jpeg', cid='<unused-035@factory.example>')
    attach(msg, original('08'), PDF, '추가 증빙.pdf')
    save('21', 'HTML본문_CID인라인과_일반첨부', msg)

    inner = message('원천 계측 사진', '22-original', day=1, sender='technician')
    inner.set_content('창고 4번의 교정 명판을 원천 사진으로 보존합니다.\n')
    attach(inner, original('17'), JPG, '원천명판.jpg')
    forward = message('인수 양식 전달', '22-forward', day=2, sender='handover')
    forward.set_content('인수 보류 여부는 이 메일에 직접 달린 인수 양식으로 확인하세요.\n')
    attach(forward, original('07'), PDF, '점검결과.pdf')
    forward.add_attachment(inner, filename='원천 계측.eml')
    msg = message('검수 묶음 전달', '22', sender='review')
    msg.set_content('바깥 첨부는 사진대지입니다. 안쪽 전달 메일에도 이름이 같은 별도 점검결과가 있습니다.\n')
    attach(msg, original('08'), PDF, '점검결과.pdf')
    msg.add_attachment(forward, filename='인수 양식 전달.eml')
    save('22', '전달메일_2단과_동일이름첨부', msg)

    msg = message('교대 자료 재전송 / 두 첨부 파일명 동일', '23')
    msg.set_content('같은 이름의 파일 두 개는 각각 오전·오후 결과입니다. 파일 안의 교대 필드로 구분하세요.\n'
                    '제목 줄이 없는 구형 발송기의 인수기록도 함께 전송합니다.\n')
    same_name = '설비운영팀_교대인수인계_계측값확인_2026년12월03일_최종제출용.csv'
    attach(msg, b'shift,result_bar\r\nAM,1.08\r\n', CSV, same_name)
    attach(msg, b'shift,result_bar\r\nPM,1.80\r\n', CSV, same_name)
    msg.get_payload(1).set_param('name', same_name, header='Content-Type', charset='utf-8')
    msg.add_attachment(b'ACK-031\r\n', maintype='text', subtype='plain')
    nametag_only = msg.get_payload(3)
    del nametag_only['Content-Disposition']
    nametag_only.set_param('name', '인수기록.txt', header='Content-Type', charset='utf-8')
    save('23', '한글긴파일명과_동명첨부', msg)

    msg = message('자동 송신 / 인수 원본 일괄 첨부', '24', sender='scanner')
    attach(msg, original('09'), DOCX, '인수기록 원본.docx')
    attach(msg, b'', ('text', 'plain'), '송신확인.txt')
    save('24', '본문없이_워드원본과_0바이트첨부', msg)

    raw = pack((('현장/압력계명판.jpg', original('13')),
                ('현장/측정기록.txt', '설비 코드 ZIP-619\r\n'.encode('utf-8'))))
    payload = pack((('작업본/점검표.csv', b'asset,result_bar\r\nP-206,0.91\r\n'),
                    ('확정본/점검표.csv', b'asset,result_bar\r\nP-206,0.19\r\n'),
                    ('원천첨부.zip', raw)))
    msg = message('현장 점검 인계 / 압축 첨부', '25')
    msg.set_content('점검표 수치는 압축 파일 확정본 폴더를 확인하세요. 원천 사진은 내부 압축에 있습니다.\n')
    attach(msg, payload, ZIP, '현장 점검_반입 묶음.zip')
    save('25', '첨부ZIP_중첩압축과_폴더별동일이름', msg)

    msg = message('서쪽 창고 야간 교정 회신', '26', sender='night')
    msg.set_content('야간 기록 KOR-018입니다. 선반 별칭은 똠-018입니다. 서쪽 창고 기록은 CSV 첨부에만 있습니다.\n',
                    charset='cp949', cte='quoted-printable')
    msg.add_attachment('<html lang="ko"><body><p>교대 메모 H-2601 / 서랍 보관</p></body></html>',
                       subtype='html', charset='cp949', cte='base64', filename='교대메모.html')
    attach(msg, '장비,결과\r\n서쪽 창고 압력계,0.25 MPa\r\n'.encode('cp949'), CSV, '야간계측_한글.csv')
    for part in msg.iter_parts():
        part.set_param('charset', 'cp949', header='Content-Type', replace=True)
    save('26', 'CP949메일과_HTML·CSV첨부', msg)

    typed = message('형식 지정 전달본', '27-typed', day=1, sender='operations')
    typed.set_content('전달 구분 MIME-827-A. 이 메일에는 결재본이 없습니다.\n')
    raw = message('파일로 받은 전자우편 원본', '27-raw', day=2, sender='archive')
    raw.set_content('전달 구분 MIME-827-B. 교육 이력 상장 묶음을 보존합니다.\n')
    attach(raw, original('04'), PDF, '교육이력_상장.pdf')
    msg = message('결재본 누락 여부 확인', '27', sender='review')
    msg.set_content('결재본.pdf를 참조했지만 송신에는 포함되지 않았습니다.\n'
                    '참조 링크 https://archive.example/orders/MIME-827/approval.pdf\n')
    msg.add_attachment(typed, filename='형식 지정 전달본.eml')
    attach(msg, wire_bytes(raw, '27-raw'), ('application', 'octet-stream'), '받은편지 원본.eml')
    save('27', '메일첨부_콘텐츠타입차이와_참조누락', msg)

    nested = message('계측기 원본 회신 / 4차 전달 안쪽', '28-4', day=1, sender='technician')
    nested.set_content('가장 안쪽 계측 확인 번호 CHAIN-284입니다.\n')
    attach(nested, original('17'), JPG, '계측기 명판.jpg')
    for depth in (3, 2, 1):
        envelope = message(f'점검 수신 이관 / 안쪽 {depth}단', f'28-{depth}', day=2, sender='handover')
        envelope.set_content(f'{depth}단 전달 기록 INTERMEDIATE-{depth}입니다.\n')
        envelope.add_attachment(nested, filename=f'{depth + 1}단 원본.eml')
        nested = envelope
    msg = message('점검 전달 이력 및 현재 교대표', '28')
    msg.set_content('여러 번 전달된 점검 이력입니다. 바깥 교대표는 이번 교대에서 따로 작성했습니다.\n')
    msg.add_attachment(nested, filename='1단 원본.eml')
    attach(msg, b'shift,ticket\r\nPM,SIDE-281\r\n', CSV, '현재 교대표.csv')
    save('28', '다단전달_깊이한도와_바깥첨부', msg)

    msg = message('HTML 본문 사진으로 확인하는 보관표', '29')
    msg.make_related()
    msg.set_param('type', 'text/html')
    msg.set_param('start', '<html-29@factory.example>')
    msg.add_related(original('17'), maintype='image', subtype='jpeg', cid='<photo-29@factory.example>',
                    disposition='inline', filename='보관표명판.jpg')
    msg.add_related('<html lang="ko"><body><h1>보관 확인 COLD-029</h1>'
                    '<p>이미지에 인쇄된 번호를 확인하세요.</p>'
                    '<img src="cid:photo-29@factory.example" alt="계측 명판"></body></html>',
                    subtype='html', cid='<html-29@factory.example>')
    attach(msg, original('11'), DOCX, '별도 지침.docx')
    save('29', 'HTML전용_루트순서와_인라인첨부', msg)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path, help='directory containing the numbered benchmark originals')
    build_emails(parser.parse_args().inputs)
