<?xml version="1.0" encoding="UTF-8"?>
<!-- camt.053-style statement -> internal ledger postings -->
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
  <xsl:output method="xml" indent="yes"/>
  <xsl:param name="ledger"/>
  <xsl:template match="/Document/BkToCstmrStmt/Stmt">
    <LedgerStatement ledger="{$ledger}">
      <StatementId><xsl:value-of select="Id"/></StatementId>
      <Account><xsl:value-of select="Acct/Id/Othr/Id"/></Account>
      <TotalCredits><xsl:value-of select="sum(Ntry[CdtDbtInd='CRDT']/Amt)"/></TotalCredits>
      <TotalDebits><xsl:value-of select="sum(Ntry[CdtDbtInd='DBIT']/Amt)"/></TotalDebits>
      <Postings>
        <xsl:for-each select="Ntry">
          <Posting seq="{position()}" side="{CdtDbtInd}" currency="{Amt/@Ccy}">
            <BookingDate><xsl:value-of select="BookgDt/Dt"/></BookingDate>
            <Amount><xsl:value-of select="Amt"/></Amount>
            <Reference><xsl:value-of select="NtryRef"/></Reference>
          </Posting>
        </xsl:for-each>
      </Postings>
    </LedgerStatement>
  </xsl:template>
</xsl:stylesheet>
