method Clamp(x: int, lo: int, hi: int) returns (r: int)
  requires lo <= hi
  ensures lo <= r && r <= hi
{
  r := if x < lo then lo else if x > hi then hi else x;
  assert lo <= r && r <= hi;
}
