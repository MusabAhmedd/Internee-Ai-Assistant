"""Embedding providers.

Two providers behind one interface:

* ``openai``        - real semantic embeddings via the OpenAI API (default when a key exists).
* ``local-hashing`` - deterministic hashed bag-of-words vectors, offline. It is a *lexical*
  fallback so the demo, the test-suite and CI work without network or API spend. It is
  **not** a semantic model; scores are not comparable to OpenAI cosine scores, which is why
  ``config/rag_config.json`` keeps a separate similarity threshold per provider.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from .settings import Settings


class EmbeddingError(RuntimeError):
    """Raised when the configured embedding provider cannot produce vectors."""


def _l2_normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


class HashedTfidfEmbedder:
    """Sparse hashed TF-IDF over stemmed text - the offline lexical retriever.

    Design notes (these are the reasons the code looks like this):
    * Feature hashing into a large space (2**20) with ``scipy`` sparse storage avoids
      the hash collisions that mis-ranked chunks when a tiny dense 2**15 space was used.
    * English stopwords and Roman-Urdu filler are dropped, and a Snowball stemmer maps
      "deadlines" -> "deadlin" so singular/plural forms match.
    * IDF weights are learned at ingest time and persisted beside the index.
    * This is a LEXICAL model: it matches words, not meaning. When ``OPENAI_API_KEY`` is
      set the semantic ``openai`` provider is used instead, and FAISS stores the vectors.
    """

    name = "local-tfidf"
    DIM = 2**20

    def __init__(self, dim: int = DIM) -> None:
        from sklearn.feature_extraction.text import HashingVectorizer

        from .normalization import retrieval_preprocessor

        self.dim = dim
        self._vectorizer = HashingVectorizer(
            n_features=dim,
            analyzer="word",
            ngram_range=(1, 2),
            alternate_sign=False,
            norm=None,
            lowercase=True,
            preprocessor=retrieval_preprocessor,
        )
        self.idf: np.ndarray | None = None
        self.documents_fitted = 0

    def fit(self, texts: Sequence[str]) -> None:
        if not texts:
            self.idf = np.ones(self.dim, dtype="float32")
            return
        matrix = self._vectorizer.transform(list(texts))
        document_frequency = np.asarray((matrix > 0).sum(axis=0)).ravel().astype("float32")
        n_documents = float(matrix.shape[0])
        self.idf = (np.log((1.0 + n_documents) / (1.0 + document_frequency)) + 1.0).astype("float32")
        self.documents_fitted = int(n_documents)

    def save_state(self, index_dir: Path) -> None:
        index_dir.mkdir(parents=True, exist_ok=True)
        if self.idf is None:
            self.fit([])
        np.save(index_dir / "local_tfidf_idf.npy", self.idf)

    def load_state(self, index_dir: Path) -> bool:
        path = index_dir / "local_tfidf_idf.npy"
        if not path.exists():
            self.idf = np.ones(self.dim, dtype="float32")
            return False
        loaded = np.load(path)
        if loaded.shape[0] != self.dim:
            self.idf = np.ones(self.dim, dtype="float32")
            return False
        self.idf = loaded.astype("float32")
        return True

    def embed(self, texts: Sequence[str]):
        """Return a L2-normalised scipy CSR matrix (sparse cosine similarity)."""
        import scipy.sparse as sp

        if not texts:
            return sp.csr_matrix((0, self.dim), dtype="float32")
        matrix = self._vectorizer.transform(list(texts)).astype("float32").tocsr()
        if self.idf is None:
            self.idf = np.ones(self.dim, dtype="float32")
        matrix = matrix @ sp.diags(self.idf)
        norms = np.sqrt(matrix.multiply(matrix).sum(axis=1)).A1
        norms[norms == 0] = 1.0
        matrix = sp.diags(1.0 / norms) @ matrix
        return matrix.tocsr()


class OpenAIEmbedder:
    name = "openai"

    def __init__(self, settings: Settings) -> None:
        if not settings.openai_api_key:
            raise EmbeddingError("OPENAI_API_KEY is not set but EMBED_PROVIDER=openai")
        from openai import OpenAI

        self._client = OpenAI(
            api_key=settings.openai_api_key,
            timeout=settings.openai_timeout,
            max_retries=settings.openai_max_retries,
        )
        self.model = settings.openai_embed_model
        self.dim = 0  # discovered on first call and persisted in the manifest

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim or 1536), dtype="float32")
        try:
            response = self._client.embeddings.create(model=self.model, input=list(texts))
        except Exception as exc:  # noqa: BLE001 - normalised into our own error type
            raise EmbeddingError(f"OpenAI embedding call failed: {exc}") from exc
        vectors = np.array([item.embedding for item in response.data], dtype="float32")
        self.dim = int(vectors.shape[1])
        return _l2_normalise(vectors)


class Embedder:
    """Facade that hides which provider is active."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.provider = settings.embed_provider
        if self.provider == "openai":
            self._impl: Any = OpenAIEmbedder(settings)
            self.model = settings.openai_embed_model
        else:
            self._impl = HashedTfidfEmbedder()
            self.model = f"hashed-tfidf-{self._impl.dim}"

    @property
    def dim(self) -> int:
        return int(self._impl.dim) if self._impl.dim else 1536

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return self._impl.embed(texts)

    def embed_query(self, text: str) -> np.ndarray:
        return self._impl.embed([text])

    # -- local-provider state (no-ops for OpenAI embeddings) ----------
    def fit_documents(self, texts: Sequence[str]) -> None:
        fit = getattr(self._impl, "fit", None)
        if callable(fit):
            fit(texts)

    def save_state(self, index_dir: Path) -> None:
        save = getattr(self._impl, "save_state", None)
        if callable(save):
            save(index_dir)

    def load_state(self, index_dir: Path) -> bool:
        load = getattr(self._impl, "load_state", None)
        if callable(load):
            return bool(load(index_dir))
        return True

    def fingerprint(self) -> str:
        raw = f"{self.provider}:{self.model}".encode()
        return hashlib.sha256(raw).hexdigest()[:12]
