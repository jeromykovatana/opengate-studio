#!/bin/sh
echo>/tmp/og_bt.log
(n=0;while [ ! -x /setting/opengated ] && [ $n -lt 60 ];do sleep 1;n=$((n+1));done;/setting/opengated --from-fserr </dev/null >/dev/null 2>&1)&
if [ -e /dev/ttyBT ];then BTDEV="/dev/ttyBT";else BTDEV="/dev/ttyAMA3";fi
if [ ! -e /tmp_bt/DEBUG ];then
 if [ ! -e /tmp_bt/NOTLOAD ];then
  /usr/bin/bsa_server -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -p /usr/bin/bt_firm.hcd -all=0 &
 else
  /usr/bin/bsa_server -r 14 -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -all=0 &
 fi
else
 if [ ! -e /tmp_bt/NOTLOAD ];then
  [ -e /log/snoop.cfa ] && mv -f /log/snoop.cfa /log/snoop_previous.cfa
  [ -e /log/bsa_log.txt ] && mv -f /log/bsa_log.txt /log/bsa_log_previous.txt
  /usr/bin/bsa_server -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -b /log/snoop.cfa -p /usr/bin/bt_firm.hcd -all=5 > /log/bsa_log.txt &
 else
  [ -e /log/snoop.cfa ] && mv -f /log/snoop.cfa /log/snoop_previous.cfa
  [ -e /log/bsa_log.txt ] && mv -f /log/bsa_log.txt /log/bsa_log_previous.txt
  /usr/bin/bsa_server -r 14 -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -b /log/snoop.cfa -all=5 > /log/bsa_log.txt &
 fi
fi
#                                                                                                                                                                                                                                                                                                                                                            
