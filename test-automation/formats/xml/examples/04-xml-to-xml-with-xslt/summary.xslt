<?xml version="1.0"?>
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
  <xsl:template match="/Orders"><OrderSummary><xsl:for-each select="Order"><Order id="{@id}" total="{sum(Line/@amount)}"/></xsl:for-each></OrderSummary></xsl:template>
</xsl:stylesheet>
