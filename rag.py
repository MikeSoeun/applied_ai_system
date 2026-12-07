"""Retrieval layer for PawPal+ AI: loads the care-guide knowledge base and finds relevant sections."""

import math
import os
import re
from dataclasses import dataclass, field

KB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knowledge_base")

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how",
    "i", "if", "in", "is", "it", "its", "my", "of", "on", "or", "should", "so", "that", "the",
    "their", "them", "they", "this", "to", "what", "when", "with", "you", "your", "about", "much",
    "often", "many", "me", "we", "our", "need", "needs", "per", "get", "pet", "pets",
}

SYNONYMS = {
    "puppy": ["young", "puppies"], "puppies": ["young"], "kitten": ["young", "kittens"],
    "kittens": ["young"], "old": ["senior", "older"], "elderly": ["senior", "older"],
    "senior": ["older"], "food": ["feeding", "meal", "meals"], "feed": ["feeding", "meal"],
    "eat": ["feeding", "meal", "food"], "walk": ["walks", "exercise"], "walks": ["exercise"],
    "exercise": ["walks", "activity", "play"], "teeth": ["dental", "tooth", "brushing"],
    "pill": ["medication", "medications"], "meds": ["medication", "medications"],
    "medicine": ["medication", "medications"], "fleas": ["flea", "parasite"], "ticks": ["tick", "parasite"],
    "poison": ["toxic", "poisoning"], "poisoned": ["toxic", "poisoning"], "ate": ["toxic"],
    "litter": ["litter", "box"], "bored": ["enrichment", "play", "boredom"],
    "hot": ["heat", "heatstroke"], "heat": ["heatstroke", "hot"], "nails": ["nail", "trim"],
    "brush": ["brushing", "grooming"], "bath": ["bathing"], "water": ["hydration"],
    "drink": ["water", "hydration"], "potty": ["potty", "training"],
    "arthritis": ["joints", "stiff", "mobility", "older"], "joint": ["joints", "stiff", "mobility"],
    "joints": ["stiff", "mobility"], "energy": ["high", "activity", "exercise"],
    "energetic": ["high", "energy", "activity", "exercise"], "overweight": ["weight", "obesity", "treats"],
    "fat": ["weight", "obesity", "treats"], "chewing": ["destructive", "boredom", "stimulation"],
    "chews": ["destructive", "boredom", "stimulation"], "destroying": ["destructive", "boredom"], "weight": ["obesity", "treats"],
}


def stem(word):
    """Very light plural stemming: 'lilies' -> 'lily', 'walks' -> 'walk'."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text):
    """Lowercase, split into words, drop stopwords, and stem."""
    words = re.findall(r"[a-z]+", text.lower())
    return [stem(w) for w in words if w not in STOPWORDS and len(w) > 1]


def expand_query(text):
    """Tokenize a query and add synonyms."""
    words = [w for w in re.findall(r"[a-z]+", text.lower()) if w not in STOPWORDS and len(w) > 1]
    expanded = list(words)
    for w in words:
        expanded.extend(SYNONYMS.get(w, []))
    return [stem(w) for w in expanded]


@dataclass
class Chunk:
    """One section of a care guide."""

    chunk_id: str
    doc_title: str
    heading: str
    species: str
    text: str
    task_lines: list = field(default_factory=list)

    @property
    def source_label(self):
        return f"{self.doc_title} > {self.heading}"


@dataclass
class RetrievedChunk:
    chunk: Chunk
    score: float


def parse_document(path):
    """Split one markdown guide into Chunks (one per '## ' section)."""
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    meta = {}
    body = raw
    match = re.match(r"^---\n(.*?)\n---\n", raw, re.S)
    if match:
        for line in match.group(1).splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip()
        body = raw[match.end():]
    doc_id = os.path.splitext(os.path.basename(path))[0]
    title = meta.get("title", doc_id)
    species = meta.get("species", "all").lower()

    chunks = []
    sections = re.split(r"^## ", body, flags=re.M)
    for i, section in enumerate(s for s in sections if s.strip()):
        heading, _, content = section.partition("\n")
        task_lines = []
        text_lines = []
        for line in content.splitlines():
            if line.strip().startswith("- TASK:"):
                task_lines.append(line.strip()[len("- TASK:"):].strip())
            elif line.strip():
                text_lines.append(line.strip())
        chunks.append(
            Chunk(
                chunk_id=f"{doc_id}#{i + 1}",
                doc_title=title,
                heading=heading.strip(),
                species=species,
                text=" ".join(text_lines),
                task_lines=task_lines,
            )
        )
    return chunks


class Retriever:
    """BM25 keyword retriever over the knowledge base, with a species filter."""

    def __init__(self, kb_dir=KB_DIR, k1=1.5, b=0.75):
        if not os.path.isdir(kb_dir):
            raise FileNotFoundError(f"Knowledge base folder not found: {kb_dir}")
        self.chunks = []
        for name in sorted(os.listdir(kb_dir)):
            if name.endswith(".md"):
                self.chunks.extend(parse_document(os.path.join(kb_dir, name)))
        if not self.chunks:
            raise ValueError(f"No .md guides found in {kb_dir}")
        self.k1 = k1
        self.b = b
        self.doc_tokens = [
            tokenize(f"{c.doc_title} {c.heading} {c.doc_title} {c.heading} {c.text}") for c in self.chunks
        ]
        self.avg_len = sum(len(t) for t in self.doc_tokens) / len(self.doc_tokens)
        df = {}
        for tokens in self.doc_tokens:
            for t in set(tokens):
                df[t] = df.get(t, 0) + 1
        n = len(self.chunks)
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def _bm25(self, query_tokens, index):
        tokens = self.doc_tokens[index]
        length = len(tokens)
        score = 0.0
        for q in set(query_tokens):
            tf = tokens.count(q)
            if tf == 0:
                continue
            idf = self.idf.get(q, 0.0)
            score += idf * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * length / self.avg_len))
        return score

    def search(self, query, species=None, top_k=3, min_score=0.0):
        """Return the top_k RetrievedChunks for a query, limited to the species (plus 'all' guides)."""
        query_tokens = expand_query(query)
        if not query_tokens:
            return []
        species = (species or "").lower()
        results = []
        for i, chunk in enumerate(self.chunks):
            if species in ("dog", "cat") and chunk.species not in (species, "all"):
                continue
            score = self._bm25(query_tokens, i)
            if score > min_score:
                results.append(RetrievedChunk(chunk, round(score, 3)))
        results.sort(key=lambda r: (-r.score, r.chunk.chunk_id))
        return results[:top_k]
