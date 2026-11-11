# Veritas AP demo script

Before every demo: click **Reset demo data**, confirm the header chip shows your live model (not "mock"),
and run F01 once to warm the connection. Order matters because approved invoices consume PO quantity.

## 5 minute video

| Time | Do | Say |
|---|---|---|
| 0:00 | Overview | "AP teams get hundreds of PDFs a month. Veritas reads them with AI, but a fixed, versioned rulebook makes every decision, so each one can be explained to an auditor." |
| 0:25 | Process > Deliver email F01 (untick look-alike) | "Invoices arrive by email, so intake is a real inbox. Same pipeline as an upload." Narrate the stages as they run. Click Total to show the highlight on the page. |
| 1:10 | Point at the verdict | "Approved. Every check passed, and each one is listed. The quantity is now consumed on the PO." |
| 1:25 | Run F04 (price swap) | "The invoice total equals what the PO would charge, so a total-only check passes it. We match line by line: one price up 6%, one down 8%. Held." |
| 2:05 | Run F06 (billed beyond received) | "This is three-way matching. 80 billed against 70 received. The bar shows exactly which 10 units have no goods receipt." |
| 2:45 | Run F05 (bank change) | "New bank details do not prove fraud, but they block payment. The email draft goes to the contact already on file, never the address on the invoice." Open Exceptions, show Verify bank change and that email is not an accepted channel. |
| 3:30 | Run F07 (scanned, no PO) | "Scanned, no PO number, two POs fit equally. It will not guess. I pick PO-1005 and every check re-runs." Click Use PO-1005, show Approved and the audit entry. |
| 4:10 | Run F08 (reformatted duplicate) | "Different PDF, different number format, same invoice. Blocked on identity, not on file hash." |
| 4:30 | Overview > change price tolerance to 7, Save. Exceptions > F14 > Re-run on current policy | "Business users own the policy. It is versioned, and each decision records which version produced it." |
| 4:50 | Overview, Measured accuracy | "I measured this against 20 labelled invoices. False approvals are the number I care most about." |

## Live interview order (about 12 minutes, rehearse twice)

1. F01 happy path by email. 2. F04 price swap. 3. F06 three-way. 4. F05 bank change then verify.
5. F07 ambiguity then resolve. 6. F08 reformatted duplicate. 7. Email F13 with look-alike domain ticked (a perfect invoice held only because of who sent it).
8. Edit the policy and re-run F14.

If a live extraction misbehaves, say so, show the extracted fields and the "could not verify" flag, and correct it in the workbench. That is the product working as designed.

## Questions to expect

- **Why not let the LLM decide?** It would be non-deterministic, unauditable, and easy to talk into approving. The model only reads; rules decide.
- **How do you trust extraction?** Each value is located on the page (real bounding boxes). Values that cannot be located, or that disagree with an independent text read, are marked uncertain and force review. I do not use model confidence scores.
- **What stops double-spending a PO?** Allocation happens inside one write transaction (SQLite `BEGIN IMMEDIATE`; `SELECT ... FOR UPDATE` on Postgres). A test approves one invoice then shows a second one fails.
- **Why is the bank block not an automatic reject?** Vendors change banks legitimately. The control is verification through a trusted channel, not accusation.
- **What does 100% rules accuracy mean?** Only that the logic matches my labelled cases, which I wrote. The independent number is the live extraction run.
- **Assumptions:** GRN data, vendor bank master and prior invoices are synthetic additions. Tax is 18% GST. Only approved invoices consume PO quantity.
- **What would you build next?** Postgres, per-user roles and approval thresholds by amount, ERP posting, OCR confidence from layout models, vendor self-service portal for corrections, auto-sent emails after approval.

## Known limitations (say them before you are asked)

- Single shared password, no per-user roles. Reviewer name is typed, not authenticated.
- Mock mode only knows the bundled invoices.
- One currency per PO; no exchange-rate handling.
- Goods returns have an API but no screen.
