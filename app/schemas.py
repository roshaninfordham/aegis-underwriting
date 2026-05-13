"""Pydantic extraction schemas — the contract between LlamaParse/LlamaExtract output
and our agents.

Adopted shape from finparse-pipeline (Logan Markewich) + extended with commercial
underwriting schemas. Every field has a `description` that doubles as the
extraction prompt for the LLM-based structured extractor.

NO HALLUCINATION POLICY:
Every field produced by an LlamaExtract pass is verified against the source
markdown before being shown to the user (see `app.structured_extract.verify_field`).
If a value can't be cited back to a verbatim snippet, it is dropped.
"""
from pydantic import BaseModel, Field


# -------- CONSUMER --------

class Deduction(BaseModel):
    name: str = Field(description="Name of the deduction (e.g. Federal Tax, 401k, Health Insurance, Wage Garnishment, IRS Levy, Child Support)")
    amount: float = Field(description="Deduction amount for the current pay period in USD")
    is_court_ordered: bool = Field(
        default=False,
        description="True if this is a court-ordered or government-mandated withholding (garnishment, IRS levy, child support)",
    )


class PayStub(BaseModel):
    """Pay stub structured extraction."""
    employer_name: str = Field(description="Name of the employer / company")
    employee_name: str = Field(description="Full name of the employee")
    pay_period_start: str | None = Field(default=None, description="Pay period start date (YYYY-MM-DD)")
    pay_period_end: str | None = Field(default=None, description="Pay period end date (YYYY-MM-DD)")
    pay_frequency: str | None = Field(default=None, description="weekly | bi-weekly | semi-monthly | monthly")
    gross_pay: float = Field(description="Gross pay for the current pay period (USD)")
    net_pay: float = Field(description="Net (take-home) pay for the current pay period (USD)")
    ytd_gross_income: float | None = Field(default=None, description="Year-to-date gross income")
    deductions: list[Deduction] = Field(default_factory=list)


class Holding(BaseModel):
    symbol: str = Field(description="Ticker symbol or fund name")
    shares: float | None = Field(default=None, description="Number of shares held")
    market_value: float = Field(description="Current market value in USD")


class BrokerageAccount(BaseModel):
    account_holder: str = Field(description="Name of the account holder")
    account_number_masked: str = Field(description="Account number masked except last 4 digits, e.g. ****1234")
    statement_period_start: str | None = Field(default=None)
    statement_period_end: str | None = Field(default=None)
    total_account_value: float = Field(description="Total account value at end of period (USD)")
    cash_balance: float = Field(default=0.0, description="Cash / money market balance")
    holdings: list[Holding] = Field(default_factory=list)
    realized_gains: float | None = Field(default=None)
    unrealized_gains: float | None = Field(default=None)


class BrokerageStatement(BaseModel):
    accounts: list[BrokerageAccount] = Field(default_factory=list)


# -------- COMMERCIAL --------

class CompanyFinancials(BaseModel):
    """Top-line financials extracted from 10-K, income statement, or audited financials."""
    company_name: str = Field(description="Legal name of the company")
    period_end: str | None = Field(default=None, description="Reporting period end date")
    revenue: float | None = Field(default=None, description="Total revenue / net sales (USD)")
    ebitda: float | None = Field(default=None, description="EBITDA or operating income (USD)")
    net_income: float | None = Field(default=None, description="Net income (USD)")
    total_debt: float | None = Field(default=None, description="Total interest-bearing debt (USD)")
    cash: float | None = Field(default=None, description="Cash and cash equivalents (USD)")
    interest_expense: float | None = Field(default=None, description="Interest expense for the period (USD)")
    industry_description: str | None = Field(default=None, description="Industry / sector description")


class LoanCovenant(BaseModel):
    name: str = Field(description="Covenant name, e.g. DSCR, Leverage Ratio, Minimum Net Worth")
    threshold: str = Field(description="The threshold value as it appears in the document")
    test_frequency: str | None = Field(default=None, description="quarterly | annual | …")


class LoanAgreementSummary(BaseModel):
    borrower: str = Field(description="Borrower legal name")
    lender: str | None = Field(default=None)
    facility_amount: float | None = Field(default=None, description="Total facility size in USD")
    maturity_date: str | None = Field(default=None)
    interest_rate: str | None = Field(default=None, description="Stated interest rate or formula (e.g. SOFR + 3%)")
    covenants: list[LoanCovenant] = Field(default_factory=list)


# -------- SUPERVISOR / SYNTHESIS --------

class IncomeSource(BaseModel):
    source: str = Field(description="Employer or income source name")
    gross_monthly: float = Field(description="Gross monthly income from this source (USD)")
    document_type: str = Field(description="Source document type, e.g. pay_stub")


class AssetAccount(BaseModel):
    account: str = Field(description="Account description, e.g. 'Fidelity Brokerage ****4321'")
    value: float = Field(description="Account value in USD")
    document_type: str = Field(description="Source document type, e.g. brokerage_statement")


class Discrepancy(BaseModel):
    description: str = Field(description="What doesn't match across documents (be specific)")
    severity: str = Field(description="high | medium | low")
    category: str = Field(description="name_mismatch | address_mismatch | wage_garnishment | tax_levy | child_support | income_mismatch | asset_inconsistency | concentration | other")


class UnderwritingSummary(BaseModel):
    """Cross-document underwriting synthesis. Mirrors finparse-pipeline."""
    borrower_name: str = Field(description="Primary borrower name determined from documents")
    verified_monthly_income: float = Field(
        description=(
            "Verified gross monthly income (USD). Calculate from pay stub base salary and "
            "frequency. Exclude overtime or one-time bonuses; note them in discrepancies "
            "if material."
        ),
    )
    verified_annual_income: float = Field(description="Verified gross annual income (monthly × 12)")
    total_liquid_assets: float = Field(
        description="Sum of brokerage account values + cash balances across all asset docs"
    )
    total_monthly_obligations: float = Field(
        description=(
            "Sum of mandatory monthly obligations: child support, wage garnishments, "
            "IRS levies, court-ordered withholdings. Exclude voluntary deductions and "
            "ordinary taxes."
        ),
    )
    months_of_reserves: float = Field(description="Liquid assets ÷ verified monthly income")
    income_sources: list[IncomeSource] = Field(default_factory=list)
    asset_summary: list[AssetAccount] = Field(default_factory=list)
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    notes: str = Field(default="", description="Other observations material to underwriting")


# Registry — used by app/structured_extract.py
EXTRACTION_SCHEMAS: dict[str, type[BaseModel]] = {
    "pay_stub": PayStub,
    "bank_statement": BrokerageStatement,        # similar shape, reuse
    "brokerage_statement": BrokerageStatement,
    "10k": CompanyFinancials,
    "10q": CompanyFinancials,
    "audited_financials": CompanyFinancials,
    "income_statement": CompanyFinancials,
    "balance_sheet": CompanyFinancials,
    "loan_agreement": LoanAgreementSummary,
    "loan_disclosure": LoanAgreementSummary,
}
