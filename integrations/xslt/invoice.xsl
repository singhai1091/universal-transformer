<?xml version="1.0" encoding="UTF-8"?>
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
  <xsl:output method="xml" indent="yes"/>
  <xsl:param name="company"/>
  <xsl:template match="/Invoice">
    <InternalInvoice company="{$company}">
      <Number><xsl:value-of select="@no"/></Number>
      <Vendor><xsl:value-of select="Supplier/Name"/></Vendor>
      <Total><xsl:value-of select="sum(Line/Amount)"/></Total>
      <Lines>
        <xsl:for-each select="Line">
          <Line pos="{position()}"><xsl:value-of select="Amount"/></Line>
        </xsl:for-each>
      </Lines>
    </InternalInvoice>
  </xsl:template>
</xsl:stylesheet>
