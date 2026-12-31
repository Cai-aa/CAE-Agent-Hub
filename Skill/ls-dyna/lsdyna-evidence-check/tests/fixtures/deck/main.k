$ Synthetic fixture for offline parser tests, NOT a validated LS-DYNA model
*KEYWORD
*TITLE
Synthetic Offline Parser Deck Envelope
*CONTROL_TERMINATION
$#  endtim    endcyc     dtmin    endeng    endmas     nosol
     1.000         0       0.0       0.01.000000E8         0
*CONTROL_ENERGY
$#    hgen      rwen    slnten     rylen     irgen
         2         2         1         1         2
*DATABASE_GLSTAT
$#      dt    binary      lcur     ioopt
     0.050         1         0         1
*INCLUDE
parts/material.k
*END
