$ Synthetic offline elastic tensile coupon deck - NOT a validated LS-DYNA model
$ Hand-calc: E = 210000 MPa, A = 0.5 mm^2, L = 105 mm -> k = E*A/L = 1000 N/mm
$ Units: time=ms, length=mm, force=N, energy=N*mm, stress=MPa (N/mm^2)
*KEYWORD
*TITLE
Synthetic Elastic Tensile Coupon (Offline Demo)
*CONTROL_TERMINATION
$#  endtim    endcyc     dtmin    endeng    endmas     nosol
     1.000         0       0.0       0.01.000000E8         0
*CONTROL_ENERGY
$#    hgen      rwen    slnten     rylen     irgen
         2         2         1         1         2
*DATABASE_GLSTAT
$#      dt    binary      lcur     ioopt
     0.250         1         0         1
*DATABASE_NODOUT
$#      dt    binary      lcur     ioopt
     0.250         1         0         1
*DATABASE_BNDOUT
$#      dt    binary      lcur     ioopt
     0.250         1         0         1
*INCLUDE
parts/material_elastic.k
*END
