import os
"""
Load Vietnamese legal documents into Supabase
- Parse law metadata from content
- Chunk documents for RAG
- Store in law_documents + law_chunks tables
"""
import json
import re
import uuid
from pathlib import Path
from typing import List, Dict, Optional

import psycopg2
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")


def build_db_config() -> dict:
    return {
        "host": os.getenv("SUPABASE_DB_HOST", os.getenv("DB_HOST", "localhost")),
        "port": int(os.getenv("SUPABASE_DB_PORT", os.getenv("DB_PORT", "5432"))),
        "dbname": os.getenv("DB_NAME", os.getenv("POSTGRES_DB", "postgres")),
        "user": os.getenv("DB_USER", os.getenv("POSTGRES_USER", "postgres")),
        "password": os.getenv(
            "SUPABASE_DB_PASSWORD",
            os.getenv("DB_PASSWORD", os.getenv("POSTGRES_PASSWORD", "")),
        ),
        "sslmode": os.getenv("DB_SSL_MODE", os.getenv("SUPABASE_DB_SSLMODE", "disable")),
    }

# Map dataset types to our enum
TYPE_MAP = {
    "code": "bo_luat",
    "law": "luat",
    "decree": "nghi_dinh",
    "circular": "thong_tu",
    "decision": "quyet_dinh",
    "resolution": "nghi_quyet",
    "constitution": "hien_phap",
}

# Detect legal domain from title/content
DOMAIN_KEYWORDS = {
    "lao_dong": ["lao động", "người lao động", "người sử dụng lao động", "tiền lương", "hợp đồng lao động"],
    "doanh_nghiep": ["doanh nghiệp", "công ty", "thành lập doanh nghiệp", "cổ phần", "trách nhiệm hữu hạn"],
    "dan_su": ["dân sự", "quyền sở hữu", "thừa kế", "hợp đồng dân sự"],
    "thuong_mai": ["thương mại", "mua bán hàng hóa", "xuất nhập khẩu"],
    "thue": ["thuế", "thu nhập", "giá trị gia tăng", "thuế suất"],
    "dat_dai": ["đất đai", "quyền sử dụng đất", "thu hồi đất", "bất động sản"],
    "dau_tu": ["đầu tư", "vốn đầu tư", "nhà đầu tư", "dự án đầu tư"],
    "bhxh": ["bảo hiểm xã hội", "bảo hiểm y tế", "bảo hiểm thất nghiệp", "hưu trí"],
    "atvs_ld": ["an toàn", "vệ sinh lao động", "tai nạn lao động", "bệnh nghề nghiệp"],
    "so_huu_tri_tue": ["sở hữu trí tuệ", "bản quyền", "sáng chế", "nhãn hiệu"],
    "hinh_su": ["hình sự", "tội phạm", "hình phạt", "truy cứu"],
}

def detect_domains(title: str, content: str) -> List[str]:
    """Detect legal domains from title and content (first 5000 chars)"""
    text = (title + " " + content[:5000]).lower()
    domains = []
    for domain, keywords in DOMAIN_KEYWORDS.items():
        if any(kw in text for kw in keywords):
            domains.append(domain)
    return domains if domains else ["other"]

def extract_metadata(content: str) -> Dict:
    """Extract law number, issuer, dates from content"""
    meta = {"law_number": "", "issuer": "", "issued_date": None, "effective_date": None}
    
    # Try to find law number (Số hiệu)
    m = re.search(r'(?:Số hiệu|Số)[:\s]*([^\n]+)', content[:2000])
    if m:
        meta["law_number"] = m.group(1).strip()
    
    # Try filename-based number
    if not meta["law_number"]:
        m = re.search(r'(\d+/\d{4}/[A-Z\-]+\d*)', content[:5000])
        if m:
            meta["law_number"] = m.group(1)
    
    # Issuer
    if "QUỐC HỘI" in content[:500]:
        meta["issuer"] = "Quốc hội"
    elif "CHÍNH PHỦ" in content[:500]:
        meta["issuer"] = "Chính phủ"
    elif "THỦ TƯỚNG" in content[:500]:
        meta["issuer"] = "Thủ tướng Chính phủ"
    else:
        meta["issuer"] = "Chưa xác định"
    
    # Effective date
    m = re.search(r'(?:Ngày hiệu lực|có hiệu lực)[:\s]*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})', content[:3000])
    if m:
        date_str = m.group(1)
        if "-" in date_str:
            meta["effective_date"] = date_str
        else:
            parts = date_str.split("/")
            meta["effective_date"] = f"{parts[2]}-{parts[1]}-{parts[0]}"
    
    return meta

def chunk_document(content: str, chunk_size: int = 1500, overlap: int = 200) -> List[Dict]:
    """Split document into chunks, respecting article boundaries"""
    chunks = []
    
    # Try to split by articles (Điều)
    article_pattern = re.compile(r'(?:^|\n)((?:Điều|ĐIỀU)\s+\d+[a-z]?\.?\s*[^\n]*)', re.MULTILINE)
    articles = list(article_pattern.finditer(content))
    
    if len(articles) > 3:
        # Split by articles
        for i, match in enumerate(articles):
            start = match.start()
            end = articles[i+1].start() if i+1 < len(articles) else len(content)
            article_text = content[start:end].strip()
            
            # Extract article number
            art_match = re.match(r'(?:Điều|ĐIỀU)\s+(\d+[a-z]?)', article_text)
            article_num = art_match.group(1) if art_match else str(i+1)
            
            # If article is too long, sub-chunk it
            if len(article_text) > chunk_size * 2:
                sub_chunks = simple_chunk(article_text, chunk_size, overlap)
                for j, sc in enumerate(sub_chunks):
                    chunks.append({
                        "article": f"Điều {article_num}",
                        "clause": f"phần {j+1}" if len(sub_chunks) > 1 else None,
                        "content": sc,
                        "title": match.group(1).strip()[:200]
                    })
            else:
                chunks.append({
                    "article": f"Điều {article_num}",
                    "clause": None,
                    "content": article_text,
                    "title": match.group(1).strip()[:200]
                })
    else:
        # No articles found, simple chunking
        sub_chunks = simple_chunk(content, chunk_size, overlap)
        for i, sc in enumerate(sub_chunks):
            chunks.append({
                "article": None,
                "clause": None,
                "content": sc,
                "title": f"Phần {i+1}"
            })
    
    return chunks

def simple_chunk(text: str, size: int = 1500, overlap: int = 200) -> List[str]:
    """Simple text chunking with overlap"""
    chunks = []
    start = 0
    while start < len(text):
        end = start + size
        # Try to break at paragraph
        if end < len(text):
            newline = text.rfind('\n', start + size - overlap, end + overlap)
            if newline > start:
                end = newline
        chunks.append(text[start:end].strip())
        start = end - overlap if end < len(text) else len(text)
    return [c for c in chunks if len(c) > 50]  # Skip tiny chunks


def normalize_docs(raw_data):
    if isinstance(raw_data, list):
        return raw_data

    if isinstance(raw_data, dict):
        for key in ("documents", "docs", "data", "items", "results"):
            if key in raw_data and isinstance(raw_data[key], list):
                return raw_data[key]

    raise ValueError(
        "Unsupported JSON format. Expected a list of documents or a dict containing one "
        "of: documents/docs/data/items/results as a list."
    )


def main():
    db_config = build_db_config()
    data_path = Path(
        os.getenv("LAW_DATA_FILE", str(ROOT_DIR / "data" / "uts_vlc_processed.json"))
    )
    load_limit = int(os.getenv("LOAD_LIMIT", "0"))

    if not data_path.exists():
        raise FileNotFoundError(
            f"Data file not found: {data_path}. "
            "Set LAW_DATA_FILE or place file at data/uts_vlc_processed.json"
        )

    # Load processed data
    with open(data_path, "r", encoding="utf-8") as f:
        docs = normalize_docs(json.load(f))
    if load_limit > 0:
        docs = docs[:load_limit]
    
    print(f"📥 Loading {len(docs)} documents from {data_path}...")
    
    conn = psycopg2.connect(**db_config)
    conn.autocommit = True
    cur = conn.cursor()
    
    total_chunks = 0
    loaded_docs = 0
    skipped = 0
    
    for i, doc in enumerate(docs):
        content = doc.get("content", "")
        if not content or len(content) < 100:
            skipped += 1
            continue
        
        title = doc.get("title", "Unknown")
        doc_type = TYPE_MAP.get(doc.get("type", ""), "luat")
        meta = extract_metadata(content)
        domains = detect_domains(title, content)
        
        law_number = meta["law_number"] or doc.get("id", f"unknown-{i}")
        
        # Insert law_document
        doc_id = str(uuid.uuid4())
        try:
            cur.execute("""
                INSERT INTO law_documents (id, title, law_number, law_type, issuer, 
                    effective_date, status, domains, full_text, source_site,
                    article_count, word_count)
                VALUES (%s, %s, %s, %s, %s, %s, 'active', %s::legal_domain[], %s, 'huggingface/UTS_VLC',
                    %s, %s)
            """, (
                doc_id, title, law_number, doc_type, meta["issuer"],
                meta["effective_date"], domains, content,
                len(re.findall(r'(?:Điều|ĐIỀU)\s+\d+', content)),
                len(content.split())
            ))
        except Exception as e:
            print(f"  ❌ Doc {i} ({title[:30]}): {str(e)[:80]}")
            conn.rollback()
            conn.autocommit = True
            continue
        
        # Chunk and insert
        chunks = chunk_document(content)
        for chunk in chunks:
            try:
                cur.execute("""
                    INSERT INTO law_chunks (law_id, article, clause, title, content, domains)
                    VALUES (%s, %s, %s, %s, %s, %s::legal_domain[])
                """, (
                    doc_id, chunk["article"], chunk["clause"],
                    chunk["title"], chunk["content"], domains
                ))
                total_chunks += 1
            except Exception as e:
                pass
        
        loaded_docs += 1
        if (i+1) % 50 == 0:
            print(f"  📊 Progress: {i+1}/{len(docs)} docs, {total_chunks} chunks")
    
    # Final stats
    cur.execute("SELECT COUNT(*) FROM law_documents;")
    doc_count = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM law_chunks;")
    chunk_count = cur.fetchone()[0]
    
    print(f"\n🏆 LOAD COMPLETE!")
    print(f"  📄 Documents: {doc_count}")
    print(f"  📦 Chunks: {chunk_count}")
    print(f"  ⏭️ Skipped: {skipped} (empty)")
    
    cur.close()
    conn.close()

if __name__ == "__main__":
    main()
