<!-- EXAMPLE OUTPUT - produced by running this skill on a real arXiv paper -->
<!-- (Attention Is All You Need, abstract section). Illustrative only: not an -->
<!-- official case result and not a pre-made answer. -->

---
source: attention.pdf
sha256: bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697
segments: 16
qa: warn (fail 0 / warn 1)
translator: agent + pdftrans guardrails (glossary lock, placeholder protection)
---

# Attention Is All You Need — 双语对照

**标题译名**: 注意力即你所需

术语表：65 条已锁定（见 `glossary.csv`），覆盖 23 个出现术语。

> 图例：`[pN]` 原文页码，`Sxxx` 段号；`⚠` 需人工确认，`✗` 未通过自动核验。

<!-- page 1 -->

<a id="S001"></a>
**S001 · p1**

> Attention Is All You Need

注意力即你所需

`译法依据：标题按通行中译；术语 attention -> 注意力`

## Abstract

<a id="S002"></a>
**S002 · p1**

> Abstract

摘要

`译法依据：章节标题`

<a id="S003"></a>
**S003 · p1**

> The dominant sequence transduction models are based on complex recurrent or convolutional neural networks that include an encoder and a decoder.

主流的序列转换模型基于复杂的循环或卷积神经网络，其中包含一个编码器和一个解码器。

`译法依据：sequence transduction models 译为「序列转换模型」，锁定 序列/卷积神经网络/编码器/解码器`

<a id="S004"></a>
**S004 · p1**

> The best performing models also connect the encoder and decoder through an attention mechanism.

性能最好的模型还通过注意力机制把编码器和解码器连接起来。

`译法依据：attention mechanism -> 注意力机制`

<a id="S005"></a>
**S005 · p1**

> We propose a new simple network architecture, the Transformer, based solely on attention mechanisms, dispensing with recurrence and convolutions entirely.

我们提出一种新的简洁网络架构——变换器（Transformer），它仅基于注意力机制，完全摒弃了循环与卷积。

`译法依据：solely 用「仅」保留限定；Transformer 首次出现保留英文原名`

<a id="S006"></a>
**S006 · p1**

> Experiments on two machine translation tasks show these models to be superior in quality while being more parallelizable and requiring significantly less time to train.

在两个机器翻译任务上的实验表明，这些模型质量更优，同时更易于并行化，所需训练时间显著减少。


... (truncated; the full file has 16 segments) ...
