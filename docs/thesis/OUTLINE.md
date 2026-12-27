# Thesis outline

What each part holds and where its material comes from. The faculty asks for 50 to 100 pages in the
university's format (Appendix 2 of its thesis rules): Chapters 1 to 6 take 87. `build.sh` makes the Word file
and the PDF.

| Part | Holds | Material |
| --- | --- | --- |
| Front matter | covers, committee page, acknowledgments, contents, lists, abstract in English and Vietnamese | `front_matter.md` |
| 1. Introduction | context, problem, goals (Table 1.1), object and scope, approach, contributions | |
| 2. Background and related work | limiting algorithms, Redis, gRPC, research (2.4.1), existing systems (2.4.2), what remains open (2.5) | [lua](../../lua/README.md), [proto](../../proto/README.md), `reference_notes.md` |
| 3. Design | requirements, architecture, data model, quota and overage, lease and its bound, deny cache, failure policies, capacity model, merchants (3.9) | [DESIGN.md](../DESIGN.md) |
| 4. Implementation | build, scripts, Redis client, lease table, server, reliability, control plane, tests | module READMEs under `src/`, [control](../../control/README.md) |
| 5. Evaluation | setup, then a section per question: 5.2 to 5.10 the limiter, 5.11 the estimate for 1M checks/s, 5.12 merchants, 5.13 November, 5.14 December and the first application, 5.15 discussion | [EVALUATION.md](../EVALUATION.md), `evidence/` |
| 6. Conclusion | results against each goal (Table 6.1), limitations, future work | |
| References | Vietnamese first, then English, each sorted by author | quotes and checks in `reference_notes.md` |
| Appendix A | installation, settings, connecting a product, the management API | |

`figures/uml/` holds the diagrams' PlantUML sources; `figures/uml/render.sh` draws them.

## Rules of the text

- **Every number has a source.** A figure or table in Chapter 5 names its evidence file.
- **Every design choice has a reason and a rejected alternative.** "We use Redis `TIME` instead of the
  caller's clock because..." is the sentence examiners look for.
- **An estimate is never called a measurement.**
