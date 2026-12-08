# Project Prompt History


---

## Conversation 1 - Initial project setup

### Prompt 1 - 2026-12-04 21:45:05 UTC

[Document-Intelligence-System-Design.pdf](file:///c%3A/Users/USER/Downloads/Document-Intelligence-System-Design.pdf)

okay now i built the initial system for testing, for uploading all files(i will do it manually), backend in fastapi, front in react an mongo db, db name is "DocXAi", one table named "user" you can avoid it for now, just finish the initial code to test, a nice industry level structure to follow, use frontend, backend and ai_agent separate structure , use ollama llm, i have installed it, read the pdf carefully and use logics and validations collectly

lemme give u one files of each type to see the consistent structure, for validation from in voices the calculations should be done correctly and dynamically , no static values

[invoice_image_01.jpg](file:///c%3A/Users/USER/Downloads/invoice_sample_dataset_35_files/invoice_sample_dataset/images/jpg/invoice_image_01.jpg) [invoice_image_01.png](file:///c%3A/Users/USER/Downloads/invoice_sample_dataset_35_files/invoice_sample_dataset/images/png/invoice_image_01.png) [invoice_scan_01.tiff](file:///c%3A/Users/USER/Downloads/invoice_sample_dataset_35_files/invoice_sample_dataset/images/tiff/invoice_scan_01.tiff) [digital_invoice_01.pdf](file:///c%3A/Users/USER/Downloads/invoice_sample_dataset_35_files/invoice_sample_dataset/pdf/digital/digital_invoice_01.pdf) [scanned_invoice_01.pdf](file:///c%3A/Users/USER/Downloads/invoice_sample_dataset_35_files/invoice_sample_dataset/pdf/scanned/scanned_invoice_01.pdf) [invoice_spreadsheet_01.xlsx](file:///c%3A/Users/USER/Downloads/invoice_sample_dataset_35_files/invoice_sample_dataset/spreadsheets/excel/invoice_spreadsheet_01.xlsx) [invoice_records_01.csv](file:///c%3A/Users/USER/Downloads/invoice_sample_dataset_35_files/invoice_sample_dataset/spreadsheets/csv/invoice_records_01.csv)

read the project description also carefully

---

## Conversation 2 - Requirements and feature development

### Prompt 2 - 2026-12-05 13:28:46 UTC

okay now test it again

check if the system can handle all these file types
PDF, JPG, PNG, TIFF, XLSX, XLS, and
CSV files
just ensure this for now shortly

### Prompt 3 - 2026-12-05 13:36:26 UTC

now ensure this test
Extract text from digital PDFs, use OCR for scanned documents and images, and
parse structured spreadsheet data. Handle multi-page PDFs, multiple sheets, poor image
quality, and corrupted files.

which Ocr u used? can u tell me?
Image preprocessing can include:

- Grayscale conversion.
- Noise removal.
- Image resizing.
- Contrast enhancement.
- Deskewing (correcting tilted images).

### Prompt 4 - 2026-12-05 14:18:59 UTC

Task 2 — AI Information Extraction
Extract invoice number, invoice date, supplier name, customer name, subtotal, tax, total,
currency, and line items. Return structured JSON and handle missing or uncertain information
without inventing values.

You are an invoice information extraction system.

Extract the following fields:

1. Invoice number
2. Invoice date
3. Supplier name
4. Customer name
5. Subtotal
6. Tax
7. Total
8. Currency
9. Line items

Rules:

- Return valid JSON only.
- Do not invent missing information.
- If a field is missing, return null.
- Preserve the original meaning of the document.
- Extract every identifiable line item.
- Do not calculate missing values yourself.
- If information is uncertain, indicate that it requires review.
 u may use more specific prompt to handle things more precisely
Document text:

{extracted_text}
use **AI-assisted mapping** for all types of file no need rule based mapping , and keep the fields (invoice number, invoice date, supplier name, customer name, subtotal, tax, total,
currency, and line items) consistent from all files

```
Bill Ref | Vendor | Net Amount | VAT | Gross
```

An AI model can help determine that:

- Bill Ref = Invoice Number
- Vendor = Supplier Name
- Net Amount = Subtotal
- VAT = Tax
- Gross = Total
**The company doesn't just want AI to read invoices. It wants AI to read invoices and determine whether the information is correct.**

Implement validation rules to identify missing fields, incorrect numeric values(non negative if needed), duplicate invoices,
and inconsistencies between subtotal, tax, line items, and total amount. Flag records requiring
manual review.

line items and quantity multiplication , quantity as an positive integer(whole number), addition of tax and amount, handle tax rate dynamically (7.5% or 10% or any value) not just for a single value, in the frontend show the tax rate also to verify when the user will see it

## ** Numeric validation**
Check whether:

- Subtotal is a valid number.
- Tax is a valid number.
- Total is a valid number.
- Quantity is valid.
- Unit price is valid.
- Amount is valid.

duplicate invoice, check it by
invoice number, supplier name, customer name, total from db , so that ## **4.6 PDF-to-PDF and PDF-to-Excel cross-verification**
This is particularly important because your assignment explicitly mentions it.

They want the system to compare financial information across multiple documents.

Imagine a company receives:

[La gestion de la Comptabilité avec Odoo 13](https://images.openai.com/static-rsc-4/UupwSIMFfbUmEhGMSWCsMKB8ERrVslo1MwtmeR2G5AA0vDPuiHxRcOlz3_h53BDvgcp0R-8kg_Z_KD0txnMEzh57gwU_V9ptyCupx0OUJAlk9aB1EXA_9s0UQBcJwJQQM7-1VcCAvC7O_agHzFq739kbi0Hje7FoQ_fjBoK7Fo?purpose=inline)

**Supplier Invoice PDF**

Invoice INV-001

Total: $1,150

[Informe Final: Implementación del Sistema Contable ECB-CONT 2016 - Studocu](https://images.openai.com/static-rsc-4/R9VMX5sB_qSrGOMAYb-89gbZO01moO0g9h8JTKjXsuimv7Ih82egkXCLMkvVOnr2a9r6IzIqvrX-M6rAyP3F5R0BniTi5AdIcdKY2J8UxykB-No4q7LfSXDrpZBW03nwd4c7zf0KC53hp1blVLWOqQiJMoYxkjFsdm0E9GoMqCo?purpose=inline)

**Company Excel Register**

Invoice INV-001

Total: $1,250

Both documents refer to the same invoice.

Your system should compare them.

Field | PDF | Excel | Result

Invoice number | INV-001 | INV-001 | Match

Supplier | ABC Ltd | ABC Ltd | Match

Subtotal | 1000 | 1000 | Match

Tax | 150 | 250 | Mismatch

Total | 1150 | 1250 | Mismatch

Your application should identify that the tax and total values differ.

### **How do you implement this?**
The process is:

1. Process the PDF.
2. Process the Excel file.
3. Extract structured data from both.
4. Identify which records refer to the same invoice.
5. Compare corresponding fields.
6. Generate mismatch reports.
This requires an invoice matching mechanism.

For example:

```
def compare_invoices(pdf_invoice, excel_invoice):    fields = [        "invoice_number",        "supplier_name",        "subtotal",        "tax",        "total"    ]    mismatches = []    for field in fields:        pdf_value = pdf_invoice.get(field)        excel_value = excel_invoice.get(field)        if pdf_value != excel_value:            mismatches.append({                "field": field,                "pdf_value": pdf_value,                "excel_value": excel_value            })    return mismatches
```

This is a simplified example. A production implementation needs normalization, rounding tolerances, and matching rules.

**Important:** Don't assume every PDF and Excel file should be compared with every other file. First identify related documents using invoice numbers, supplier details, total etc.

### Prompt 5 - 2026-12-05 14:27:54 UTC

. Flag records requiring
manual review.

## **4.7 Manual review**
What happens if the system detects an error?

It should not silently accept incorrect data.

Instead, mark the document:

- `approved`
- `requires_review`
- `processing`
- `failed`
For example:

**Invoice INV-001**

Extraction status

Completed

Validation status

Requires review

**Total amount mismatch**

Expected: $1,150.00 · Extracted: $1,300.00

**Invoice date missing**

An employee must verify the original document.

The employee can inspect the original document, correct the extracted values, and approve the record.

This is called **Human-in-the-Loop (HITL)**.

It's a very important concept in real-world AI applications.

this should be done with a very precise message why the manual review is needed
what field missing, corrupted or poor quality, inconsistencies in line items  total price, tax rate , tax + total or subtotal of all items, duplicate invoice  etc

in these cases show the original record (uploaded one in left) and the ui manual review part also

### Prompt 6 - 2026-12-05 14:35:40 UTC

Task 5 — Database and Search
 Implement keyword-based filtering and semantic search.

## **6.7 Keyword-based search**
Suppose an employee searches:

```
INV-001
```

The system should find documents containing that invoice number.

Or they search:

```
ABC Technologies
```

It should find all invoices associated with that supplier.

This is keyword search.

## **6.8 Semantic search**
This is different from keyword search.

Suppose an employee searches:

```
Find invoices related to laptop purchases.
```

But the document contains:

```
Dell Inspiron 15
HP EliteBook
Lenovo ThinkPad
```

A keyword search may not find all these documents because they don't contain the exact word "laptop".

Semantic search understands meaning rather than only matching exact words.

Through embeddings.

[What is Semantic Search? | dida ML Basics](https://images.openai.com/static-rsc-4/zwOOhOzxq4FPeJ6XnU8Eux7iY4HafyV3_O7m5g42Nq9PY5wQhRrTt2URB-QD-HGAWmUQnny4xK_HYbpWFRVG3PPaJJTrWlBTa2Tv1gd7R-qRzeO8Ai1ph17SRem8nt-5oO9_iEfMJW5KQz6VyFdpbiT1fd1q1Jl3NGW06Kk2Lg0?purpose=inline)

[dida.do](https://dida.do/what-is-semantic-search?utm_source=chatgpt.com)

The process:

1. Convert extracted document text into embeddings.
2. Store embeddings in a vector database or vector index.
3. Convert the employee's search query into an embedding.
4. Compare the query vector with document vectors.
5. Return documents with similar meanings.

just check shortly and say what u have used

### Prompt 7 - 2026-12-05 14:49:51 UTC

Task 6 — Frontend
Build a simple React or Next.js interface where users can upload multiple documents, monitor
processing progress, inspect extracted information, review validation errors, correct values, and
search previously processed documents.

make the front end polished, readable and every update,working things and finished work should be interactive , every action or activity should have a nice system feedback, see if the manual updates also work properly

do a industry level design

### Prompt 8 - 2026-12-05 18:24:40 UTC

for keyword search add to validate all line items (return that doc only containing that line item avoid docs that dont have it), date, supplier, customer, inoice no

for semantic the questions can be give all mouse related invoices, so while adding in the db based on the line item add an description related to the type of products(for all products in that document) so that in can be searched in this way, do for all types of products in each db write

### Prompt 9 - 2026-12-06 17:33:16 UTC

Good (5pdf,5jpg,5png,5tiff,5XLSX,5XLS,5CSV,2 miltipage pdf (digital, 3 page each), 2 scanned multi page pdf (3page each), 2 multipage excel sheet

Missing values 1 or 2 or 3 missing values from each type of file also include one multi page pdf/scanned pdf and excel

Tax mis match, line item calculation mismatch, subtotal and total mismatch from all types (including multi page)

Some with blurry image, but all correct extraction

Some with duplicate invoices, cross file type

create good amount of files but not too many to test the automatic testing with ground truth result matching
for multi page pdf and excel keep 3 pages/sheet ,dont do many
just create it
Task 7 — Testing and Evaluation
Write automated tests for document processing, OCR, spreadsheet parsing, AI extraction,
validation, API endpoints, and failure scenarios. Evaluate the system using a labeled dataset
and report actual extraction accuracy, processing time, document success rate, and failure rate.

test later, just create and store somewhere

### Prompt 10 - 2026-12-06 18:10:24 UTC

now test it and save results as shown in the description

AI Engineer
Project: AI-Powered Document Intelligence System
Submission Deadline: 5 Days
Scenario
A company receives thousands of business documents daily, financial data including invoices,
receipts, scanned PDFs, images, Excel spreadsheets, and CSV files (Pdf pages are apporx
1000 pages). Employees manually extract invoice details, verify financial calculations, and enter
the information into internal systems, pdf - pdf cross verification , pdf - excel cross verification.
This process is time-consuming and prone to errors. The company wants an AI-powered
document intelligence system that automates document processing, extracts structured
information, validates results, and makes the data searchable through an API and web
interface.
Assignment
Task 1 — Document Processing
Design and implement a system that accepts multiple PDF, JPG, PNG, TIFF, XLSX, XLS, and
CSV files. Extract text from digital PDFs, use OCR for scanned documents and images, and
parse structured spreadsheet data. Handle multi-page PDFs, multiple sheets, poor image
quality, and corrupted files.
Task 2 — AI Information Extraction
Extract invoice number, invoice date, supplier name, customer name, subtotal, tax, total,
currency, and line items. Return structured JSON and handle missing or uncertain information
without inventing values.
Task 3 — Data Validation
Implement validation rules to identify missing fields, incorrect numeric values, duplicate invoices,
and inconsistencies between subtotal, tax, line items, and total amount. Flag records requiring
manual review.
Task 4 — Backend API
Build REST APIs for document uploads, processing status, extracted results, document search,
manual corrections, and failed-job reprocessing. Use background processing for
time-consuming OCR and AI operations.
Task 5 — Database and Search
Design a database to store document metadata, extracted text, structured results, validation
errors, and processing history. Implement keyword-based filtering and semantic search.
Task 6 — Frontend
Build a simple React or Next.js interface where users can upload multiple documents, monitor
processing progress, inspect extracted information, review validation errors, correct values, and
search previously processed documents.
Task 7 — Testing and Evaluation
Write automated tests for document processing, OCR, spreadsheet parsing, AI extraction,
validation, API endpoints, and failure scenarios. Evaluate the system using a labeled dataset
and report actual extraction accuracy, processing time, document success rate, and failure rate.
Technology Requirements
Suggested technologies include React/Next.js, Node.js/NestJS, Python-based OCR tools,
pandas/openpyxl, an LLM API, PostgreSQL or MongoDB, Redis/BullMQ, and a vector
database. Candidates may choose alternatives and explain their design decisions.
Deliverables
Submit within five days:
1. Git repository containing the source code.
2. README and setup instructions.
3. Architecture diagram and database schema.
4. Working backend API and frontend.
5. PDF, image, Excel, and CSV processing pipelines.
6. Automated tests and test results.
7. Evaluation report with actual measured metrics.
8. Recorded walkthrough of the working application.
9. AI prompts and disclosure of AI-assisted development, where applicable.
The candidate should ensure smooth performance, high speed, scalability, reliability, and strong
security.

### Prompt 11 - 2026-12-06 18:54:30 UTC

also add duplicate invoice for same type of file, the system currently dont upload it at all, upload it then show the match like cross file type.

also for every file after upload add button update(after save correction and approve) which u already did i think, also add a delete button also to delete it if i want to , the line items[1] it showss like this, remove the [] show like Line Items 1 like this,
the pending review and queued is not colored like failed, approved or processing , use standard color also

for stong strong security do something, also add a login system and role "admin" can only access this page

### Prompt 12 - 2026-12-06 18:57:40 UTC

how to set admin name and pass?

### Prompt 13 - 2026-12-06 18:59:17 UTC

is the auth secret key one time add?

### Prompt 14 - 2026-12-06 20:46:13 UTC

when many uploads are queued , then while manual review if i clicl update correction, it gets api timeout (only when many uploads are queued) but approve works fine

### Prompt 15 - 2026-12-06 22:21:27 UTC

well the update and delete should be for per invoice not per file , because for a multi page file , i need to delete some inside it, not whole

also the digital pdf, scanned pdf,tiff,png,jpg , the left side original image is small, make it standard side to comapre with the extracted one side by side

### Prompt 16 - 2026-12-06 22:46:44 UTC

but how to delete failed files that are corrupted, no delete option after clicking it ,

also in search option add options to search by real file name that supports with and without extension, include it in keyword search
also after keyword and semantic search the date and size is not shown in ui fix it also

### Prompt 17 - 2026-12-06 22:50:25 UTC

after deleting the corrupt file the extracted file should close from ui

### Prompt 18 - 2026-12-06 22:58:02 UTC

inside a doc if i delete all invoices , it should be deleted from the main ui also, beseause if i visit it again it shows no file extracted

### Prompt 19 - 2026-12-06 23:06:22 UTC

in case of files that has no resolving issue the review status should be different than that has flagged some problems

in multi page if all invoice okay then that has no problem, but if one invoice has a problem that should be flagged

### Prompt 20 - 2026-12-06 23:18:38 UTC

check please if the cross format duplicate msg okay accross files, also check if msg is okay for the file which was uploaded earlier, becase that will flag too even after approval

### Prompt 21 - 2026-12-06 23:24:46 UTC

okay all good but all tested files contain only 1 line items, now create just just 5 more files
one with multi page pdf, 3 jpg , one multipage excel

all files have 3 pages/sheets that will have inline miltiplication mismatch , subtotal mismatch and one correct for each file type , just create dont test, i will test it name it as (many_insile_test) as prefix for all

### Prompt 22 - 2026-12-06 23:38:21 UTC

can u make one for e line items, 2 wrong multiplication, wrong subtotal , total , and wrong tax rate? just one invoice of csv

### Prompt 23 - 2026-12-07 17:43:21 UTC

can u change the semantic searches embedding for searches like
suppose a doc has 3 line items mouse, wireless keyboard, gaming monitor

if i search find products related to mouse/keyboard/monitor those wilse show

you can add a embedding like

this dic has a monitor product / has a mouse/ has a keyboard etc like this , so the searches are good

### Prompt 24 - 2026-12-07 18:05:36 UTC

can u prepare a architecture diagram in a draw.io format , which has a nice flow and branch direction and a database schema? use simple draw.io

### Prompt 25 - 2026-12-07 19:13:20 UTC

do the test again  which you did before for documents and their ground truth

check for if all corrupted/locked/empty files are detected correctly, if all missing values are detected correctly, all values llm needs are extracted correctly and inline calculations, subtotal, total, tax rate , tax rate adding , if all inconsistent docs identified, all good identified, also check which files to test , there are some files which should not be tested , after testing keep only that code and files in the tests file , remove other files in tests , no need

### Prompt 26 - 2026-12-07 23:30:09 UTC

https://cottagehomecare.com/

follow this visual branding and design dtyle in ui and [Screenshot 2026-12-08 052304.png](file:///c%3A/Users/USER/Pictures/Screenshots/Screenshot%202026-12-08%20052304.png) [Screenshot 2026-12-08 052238.png](file:///c%3A/Users/USER/Pictures/Screenshots/Screenshot%202026-12-08%20052238.png) [Screenshot 2026-12-08%20052201.png](file:///c%3A/Users/USER/Pictures/Screenshots/Screenshot%202026-12-08%20052201.png) update
